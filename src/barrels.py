import json
import os
import tempfile
import threading
import gc
import hashlib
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

#  helper for staleness detection
def file_fingerprint(path):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()
    except FileNotFoundError:
        return None

#Staleness detection
def barrels_are_current(inverted_index_path, lexicon_path, barrel_dir):
    meta_path = os.path.join(barrel_dir, "barrels_meta.json")
    if not os.path.exists(meta_path):
        return False
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        if meta.get("inverted_index_fingerprint") != file_fingerprint(inverted_index_path):
            return False
        if meta.get("lexicon_fingerprint") != file_fingerprint(lexicon_path):
            return False
        return all(os.path.exists(os.path.join(barrel_dir, f"{ch}.json")) for ch in LETTERS)
    except Exception:
        return False

class BarrelStore:
    #  Added create=False
    def __init__(self, folder, letters=LETTERS, cache_size=8, create=False):
        self.folder = folder
        self.letters = letters
        self.cache_size = cache_size #set to 8 barrels to keep RAM under 2 BG
        
        #  Missing-barrel handling
        if create:
            # creating folder of barrels if not existing
            os.makedirs(folder, exist_ok=True)
            # Ensure all 27 files exist on disk
            for ch in letters:
                if not os.path.exists(self._path(ch)):
                    self._write_atomic(ch, {})
        else:
            # Search must not use empty files from an incomplete build
            if not os.path.exists(folder):
                raise FileNotFoundError(f"Barrel folder {folder} is missing. Build it first.")
            for ch in letters:
                if not os.path.exists(self._path(ch)):
                    raise FileNotFoundError(f"Barrel file {ch}.json is missing. Build it first.")
        
        # intialized the Cache Object remembring order of barrels loaded
        self._cache = OrderedDict() 
        # Ensuring no two users can acces the cache at the same tim 
        self._cache_lock = threading.RLock()
        
        # Create a separate lock for each letter so that adding doc to z.json does not block search on a.json
        self._locks = {ch: threading.RLock() for ch in letters}

    def _path(self, ch):
        # Get the full file path for a specific barrel.
        # os.path.join is used because Windows uses \ and Linux/Mac uses / This makes the code work on any computer
        return os.path.join(self.folder, f"{ch}.json")

    def _read_file(self, ch):
        # opening barrel file from the disk and turninig the JSON text into a dictionary
        # with open automatically closes the file after reading
        # json.load creates millions of small lists, the garbage collector only slows it down so it is stopped while reading
        gc.disable()
        try:
            with open(self._path(ch), "r", encoding="utf-8") as f:
                return json.load(f)
        finally:
            # garbage collector is always turned on again, even if reading fails
            gc.enable()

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
    
    # Stream to disk instead of using a giant RAM dictionary
    def build_from_jsonl(self, jsonl_path, lexicon_path, id_to_word):
        print("Streaming inverted index into barrels...")
        
        meta_path = os.path.join(self.folder, "barrels_meta.json")
        if os.path.exists(meta_path):
            os.remove(meta_path)

        tmp_handles = {}
        first_entry = {ch: True for ch in self.letters}
        
        # Open temporary files for all 27 barrels
        for ch in self.letters:
            tmp_path = self._path(ch) + ".build_tmp"
            tmp_handles[ch] = open(tmp_path, "w", encoding="utf-8")
            tmp_handles[ch].write("{")

        # opens the file and read it one line at a time
        with open(jsonl_path, 'r', encoding='utf-8') as f:
            for line in f:
                if not line.strip(): 
                    continue
                    
                record = json.loads(line)

                # a line is either {"word_id": ..., "postings": ...} or [word_id, postings]
                if isinstance(record, dict):
                    wid = str(record["word_id"])
                    postings = record["postings"]
                else:
                    wid = str(record[0])
                    postings = record[1]
                
                # find the actual word using the ID
                word = id_to_word.get(wid, "")
                
                # determine which barrel it belongs to
                ch = barrel_key(word)
                if ch not in tmp_handles:
                    ch = "#"
                    
                # Write directly to the temp file
                if not first_entry[ch]:
                    tmp_handles[ch].write(",")
                tmp_handles[ch].write(f"{json.dumps(wid)}:{json.dumps(postings, separators=(',', ':'))}")
                first_entry[ch] = False
                
        # Close and swap files
        for ch in self.letters:
            tmp_handles[ch].write("}")
            tmp_handles[ch].close()
            os.replace(self._path(ch) + ".build_tmp", self._path(ch))
            self._cache_put(ch, self._read_file(ch))

        # Write metadata
        meta = {
            "inverted_index_fingerprint": file_fingerprint(jsonl_path),
            "lexicon_fingerprint": file_fingerprint(lexicon_path)
        }
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f)

    # adding a new document to the barrels 
    def add_document_batch(self, doc_id, words, id_to_word):
        # words is a list of (word_id, [tf, in_title, first_pos]) for ONE new document
        # postings are stored flat like [doc_id, tf, in_title, first_pos, doc_id, tf, ...]
        if not words:
            return

        #  Invalidate metadata before changing any barrel
        meta_path = os.path.join(self.folder, "barrels_meta.json")
        if os.path.exists(meta_path):
            os.remove(meta_path)

        # group the words by barrel so every barrel is rewritten only once
        grouped = {}
        for wid, posting in words:
            word = id_to_word.get(str(wid))
            # a word that is not in id_to_word would go to the wrong barrel and never be found
            # so stop here, the Lexicon must be updated before adding the document
            if word is None:
                raise KeyError(f"word id {wid} is not in id_to_word - update the Lexicon first")
            ch = barrel_key(word)
            grouped.setdefault(ch, []).append((str(wid), posting))

        for ch, items in grouped.items():
            # only one thread can change this barrel at a time
            with self._locks[ch]:
                # dict() copies the barrel, the old lists are never changed (see the + below)
                data = dict(self._load(ch))
                for wid, posting in items:
                    entry = [doc_id] + posting              # [doc_id, tf, in_title, first_pos]
                    # + makes a NEW list, so the cache is not touched if the write fails
                    data[wid] = data.get(wid, []) + entry
                self._write_atomic(ch, data)
                self._cache_put(ch, data)

    # searching 
    def get_postings(self, word, word_id):
        # Determine which barrel file to load
        ch = barrel_key(word)

        # Load that specific barrel and fetch the postings for the word_id
        return self._load(ch).get(str(word_id))

    def get_postings_by_ids(self, word_ids, id_to_word):
        # word_ids is a list of word ids, returns {word_id: postings}
        # id_to_word is needed because the barrel of a word depends on its first letter
        # only the barrels of these words are loaded
        barrel_of = {}
        for wid in word_ids:
            barrel_of[wid] = barrel_key(id_to_word.get(str(wid)))

        loaded = {ch: self._load(ch) for ch in set(barrel_of.values())}

        result = {}
        for wid in word_ids:
            p = loaded[barrel_of[wid]].get(str(wid))
            if p is not None:
                result[wid] = p
        return result

    def get_postings_multi(self, terms, lexicon):
        # 1. Find exactly which barrels are needed for the query
        needed = {barrel_key(w) for w in terms}

        # 2. Load ONLY those barrels
        loaded = {ch: self._load(ch) for ch in needed}

        # 3. Extract postings for each term
        result = {}
        for w in terms:
            wid = lexicon.get(w)
            if wid is None:
                continue

            # Handle the teammate's [id, df] format
            if isinstance(wid, list):
                wid = wid[0]

            p = loaded[barrel_key(w)].get(str(wid))
            if p is not None:
                result[w] = p
        return result
