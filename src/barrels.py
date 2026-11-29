import json
import os
import tempfile
import threading
from collections import OrderedDict

LETTERS = "abcdefghijklmnopqrstuvwxyz#"

# deciding to which barrel a word should go 
def barrel_key(word):
    #handling "" and Null values , they go to misc barrel
    if word == "" or word is None:
        return "#"
    #Converted to lower because Search engines are case sensitive 
    c = word[0].lower()
    if "a" <= c <= "z":
        return c
    else:
        return "#"





   
class BarrelStore:
    def __init__(self, folder, letters=LETTERS, cache_size=8):
        self.folder = folder
        self.letters = letters
        self.cache_size = cache_size #set to 8 barrels to keep RAM under 2 BG
        
        # creating folder of barrels if not existing
        os.makedirs(folder, exist_ok=True)
        
       # intialized the Cache Object remembring order of barrels loaded
        self._cache = OrderedDict() 
       # Ensuring no two users can acces the cache at the same tim 
        self._cache_lock = threading.RLock()
        
        # Create a separate lock for each letter so that adding doc to z.json does not block search on a.json
        self._locks = {ch: threading.RLock() for ch in letters}
        
        # Ensure all 27 files exist on disk
        # if not then it will create 
        for ch in letters:
            if not os.path.exists(self._path(ch)):
                self._write_atomic(ch, {})

    def _path(self, ch):
        # Get the full file path for a specific barrel.
        # os.path.join is used because Windows uses \ and Linux/Mac uses / This makes the code work on any computer
        return os.path.join(self.folder, f"{ch}.json")

    def _read_file(self, ch):
        # opening barrel file from the disk and turninig the JSON text into a dictionary
        # with open automatically closes the file after reading
        with open(self._path(ch), "r", encoding="utf-8") as f:
            return json.load(f)

    # writing data to the disk 
    def _write_atomic(self, ch, data):
        # Geting the file path 
        path = self._path(ch)
        
        # Create a simple temporary path 
        # coz if system crash the original dta will be lost 
        tmp_path = path + ".tmp"
        
        # Write the data to the temporary file first
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
            
        # Replacing the temp file with the actual one 
        os.replace(tmp_path, path)

# memory management functionds 

    def _cache_put(self, ch, data):
        # lock the cache so only one thread modify it at one time to prevent racing 
        with self._cache_lock:
            # saves barrel data into the OrderedDict under the key ch
            self._cache[ch] = data
            # Move this barrel to the most recently used end of the cache
            self._cache.move_to_end(ch)
            # If the cache is full remove the least recently used items
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
    
    
    # deciding from where to read the barrel from the cache or from the disk 
    

    def _load(self, ch):
        # check if the barrel is already in RAM read from there 
        with self._cache_lock:
            if ch in self._cache:
                self._cache.move_to_end(ch) # since it has been now most recently accesed so bring it to the most recent end of cache 
                return self._cache[ch]

        # if not in cache read it from the hard drive and put it into the cache 
        data = self._read_file(ch)

        # Put it into the cache safely
        with self._cache_lock:
            # if another thread has cached the file we dont have to recache it 
            # the second thread to finish will discard the own copy as it will see that it is already in cahe and thus saves the ram 
            if ch in self._cache:
                self._cache.move_to_end(ch)
                return self._cache[ch]
            self._cache_put(ch, data)
            
        return data
    

    def build_from_jsonl(self, jsonl_path, id_to_word):
        print("Streaming inverted index into barrels...")
        
        # Create 27 empty buckets in RAM to hold the data temporarily
        grouped = {ch: {} for ch in self.letters}
        
        # opens the file and read it one line at a time
        with open(jsonl_path, 'r', encoding='utf-8') as f:
            for line in f:
                if not line.strip(): 
                    continue
                    
                record = json.loads(line)
                wid = str(record["word_id"])
                postings = record["postings"]
                
                # find the actual word using the ID
                word = id_to_word.get(wid)
                if word is None:
                    word = ""
            
                
                # determine which barrel it belongs to
                ch = barrel_key(word)
                if ch not in grouped:
                    ch = "#"
                    
                # Put the postings into the correct bucket
                grouped[ch][wid] = postings
                
        # Now write the 27 buckets to their respective files on disk
        # Added everything to files after processing so that it does not require openeineg and closing the hard drive multiple times 
        for ch in self.letters:
            with self._locks[ch]:
                self._write_atomic(ch, grouped[ch])
                self._cache_put(ch, grouped[ch])
