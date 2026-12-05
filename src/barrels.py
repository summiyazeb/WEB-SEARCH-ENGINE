
import json
import os
import threading
import hashlib
from collections import OrderedDict

LETTERS = "abcdefghijklmnopqrstuvwxyz#"

# 🚨 FIX: We define file_fingerprint here so we don't depend on forward_index.py
def file_fingerprint(path):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()
    except FileNotFoundError:
        return None

def barrel_key(word):
    """Return the first-letter barrel for a word."""
    if not word:
        return "#"

    first = word[0].lower()
    if "a" <= first <= "z":
        return first

    return "#"


def barrels_are_current(inverted_index_path, lexicon_path, barrel_dir):
    """Check input  and confirm that every barrel exists."""
    meta_path = os.path.join(barrel_dir, "barrels_meta.json")

    if not os.path.isdir(barrel_dir) or not os.path.isfile(meta_path):
        return False

    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)

        if meta.get("inverted_index_fingerprint") != file_fingerprint(
            inverted_index_path
        ):
            return False

        if meta.get("lexicon_fingerprint") != file_fingerprint(lexicon_path):
            return False

        return all(
            os.path.isfile(os.path.join(barrel_dir, f"{ch}.json"))
            for ch in LETTERS
        )

    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        return False


class BarrelStore:
    """Store inverted-index postings in first-letter JSON barrel files."""

    def __init__(self, folder, letters=LETTERS, cache_size=8, create=False):
        self.folder = folder
        self.letters = letters
        self.cache_size = cache_size

        if cache_size < 1:
            raise ValueError("cache_size must be at least 1")

        if create:
            os.makedirs(folder, exist_ok=True)

            # Create missing barrel files for a new build.
            for ch in letters:
                if not os.path.exists(self._path(ch)):
                    self._write_atomic(ch, {})
        else:
            # Search must not use empty files from an incomplete build.
            meta_path = os.path.join(folder, "barrels_meta.json")
            if not os.path.isfile(meta_path):
                raise FileNotFoundError(
                    "barrels_meta.json is missing. Build the barrels first."
                )

            if not os.path.isdir(folder):
                raise FileNotFoundError(
                    f"Barrel folder {folder} is missing. Build it first."
                )

            for ch in letters:
                if not os.path.isfile(self._path(ch)):
                    raise FileNotFoundError(
                        f"Barrel file {ch}.json is missing. Build it first."
                    )

        self._cache = OrderedDict()
        self._cache_lock = threading.RLock()
        self._locks = {ch: threading.RLock() for ch in letters}

    def _path(self, ch):
        """Return the path for one barrel file."""
        return os.path.join(self.folder, f"{ch}.json")

    def _read_file(self, ch):
        """Read one barrel from disk."""
        with open(self._path(ch), "r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, dict):
            raise ValueError(f"Invalid barrel file: {self._path(ch)}")

        return data

    def _write_atomic(self, ch, data):
        """Write a barrel to a temporary file, then replace the old file."""
        path = self._path(ch)
        tmp_path = path + ".tmp"

        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, separators=(",", ":"))

            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def _cache_put(self, ch, data):
        """Add a barrel to the LRU cache."""
        with self._cache_lock:
            self._cache[ch] = data
            self._cache.move_to_end(ch)

            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)

    def _load(self, ch):
        """Load a barrel from cache or disk."""
        with self._cache_lock:
            if ch in self._cache:
                self._cache.move_to_end(ch)
                return self._cache[ch]

        data = self._read_file(ch)

        with self._cache_lock:
            # Another thread may have loaded this barrel while we were reading.
            if ch in self._cache:
                self._cache.move_to_end(ch)
                return self._cache[ch]

            self._cache_put(ch, data)

        return data

    def build_from_jsonl(self, jsonl_path, lexicon_path, id_to_word):
        """Stream the inverted index into temporary barrel files."""
        os.makedirs(self.folder, exist_ok=True)

        # Remove old metadata first so a failed rebuild cannot look current.
        meta_path = os.path.join(self.folder, "barrels_meta.json")
        if os.path.exists(meta_path):
            os.remove(meta_path)

        # Load document frequencies for input validation.
        with open(lexicon_path, "r", encoding="utf-8") as f:
            lexicon = json.load(f)

        id_to_df = {}
        for word, info in lexicon.items():
            if not isinstance(info, list) or len(info) != 2:
                raise ValueError(f"Invalid Lexicon entry for {word!r}")

            wid = str(info[0])
            id_to_df[wid] = info[1]

            # Confirm that the supplied reverse mapping matches the Lexicon.
            if id_to_word.get(wid) != word:
                raise ValueError(
                    f"Reverse Lexicon mapping does not match word ID {wid}"
                )

        tmp_handles = {}
        first_entry = {ch: True for ch in self.letters}
        last_word_id = None
        posting_counts = {}

        try:
            # Open one temporary output file for each barrel.
            for ch in self.letters:
                tmp_path = self._path(ch) + ".build_tmp"
                tmp_handles[ch] = open(tmp_path, "w", encoding="utf-8")
                tmp_handles[ch].write("{")

            # Read one inverted-index record at a time.
            with open(jsonl_path, "r", encoding="utf-8") as source:
                for line_number, line in enumerate(source, start=1):
                    if not line.strip():
                        continue

                    record = json.loads(line)

                    # Support the project's [word_id, flat_postings] format.
                    if isinstance(record, dict):
                        wid = str(record["word_id"])
                        postings = record["postings"]
                    else:
                        wid = str(record[0])
                        postings = record[1]

                    word = id_to_word.get(wid)
                    if word is None:
                        raise ValueError(
                            f"Word ID {wid} is not in the Lexicon. "
                            "Rebuild the Lexicon and Inverted Index."
                        )

                    if wid not in id_to_df:
                        raise ValueError(
                            f"Word ID {wid} is missing from the Lexicon."
                        )

                    if not isinstance(postings, list) or len(postings) % 4 != 0:
                        raise ValueError(
                            f"Invalid posting length for word ID {wid} "
                            f"on line {line_number}"
                        )

                    # Document IDs must be strictly increasing.
                    doc_ids = postings[0::4]
                    if any(
                        doc_ids[i] >= doc_ids[i + 1]
                        for i in range(len(doc_ids) - 1)
                    ):
                        raise ValueError(
                            f"Document IDs are not increasing for word ID {wid}"
                        )

                    # The number of postings must match Lexicon document frequency.
                    if len(doc_ids) != id_to_df[wid]:
                        raise ValueError(
                            f"DF mismatch for {word!r}: "
                            f"Lexicon={id_to_df[wid]}, postings={len(doc_ids)}"
                        )

                    # Input records are expected in increasing word-ID order.
                    try:
                        numeric_wid = int(wid)
                    except ValueError as exc:
                        raise ValueError(f"Invalid word ID: {wid}") from exc

                    if last_word_id is not None and numeric_wid <= last_word_id:
                        raise ValueError(
                            "Inverted Index records are not in increasing word-ID order"
                        )
                    last_word_id = numeric_wid

                    ch = barrel_key(word)
                    if ch not in tmp_handles:
                        raise ValueError(
                            f"Barrel {ch!r} is not included in this BarrelStore"
                        )

                    # Write this word directly to its temporary barrel.
                    if not first_entry[ch]:
                        tmp_handles[ch].write(",")

                    tmp_handles[ch].write(
                        f"{json.dumps(wid)}:"
                        f"{json.dumps(postings, separators=(',', ':'))}"
                    )
                    first_entry[ch] = False
                    posting_counts[wid] = len(doc_ids)

            # Every Lexicon word must have a matching Inverted Index record.
            if len(posting_counts) != len(id_to_df):
                raise ValueError(
                    "The Lexicon and Inverted Index contain different word counts."
                )

            # Finish and close every temporary JSON object before replacing files.
            for ch in self.letters:
                tmp_handles[ch].write("}")
                tmp_handles[ch].close()

            # Replace the old barrel files only after all temporary files are ready.
            for ch in self.letters:
                os.replace(
                    self._path(ch) + ".build_tmp",
                    self._path(ch)
                )

        except BaseException:
            # Close any files that are still open.
            for handle in tmp_handles.values():
                if not handle.closed:
                    handle.close()

            # Remove temporary files left by a failed build.
            for ch in self.letters:
                tmp_path = self._path(ch) + ".build_tmp"
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

            raise

        # Write metadata only after every barrel has been replaced successfully.
        meta = {
            "inverted_index_fingerprint": file_fingerprint(jsonl_path),
            "lexicon_fingerprint": file_fingerprint(lexicon_path),
            "num_words": len(posting_counts),
        }

        meta_tmp = meta_path + ".tmp"
        try:
            with open(meta_tmp, "w", encoding="utf-8") as f:
                json.dump(meta, f, separators=(",", ":"))

            os.replace(meta_tmp, meta_path)
        finally:
            if os.path.exists(meta_tmp):
                os.remove(meta_tmp)

        # Clear cached data so later reads use the newly built files.
        with self._cache_lock:
            self._cache.clear()

        print("Barrels built successfully.")

    def add_document_batch(self, doc_id, words, id_to_word):
        """
        Add postings for one new document.
        """
        if not words:
            return

        grouped = {}

        # Group words so each affected barrel is rewritten only once.
        for wid, posting in words:
            word = id_to_word.get(str(wid))
            if word is None:
                raise KeyError(
                    f"Word ID {wid} is not in id_to_word. Update the Lexicon first."
                )

            if len(posting) != 3:
                raise ValueError(
                    "Each posting must contain [tf, in_title, first_pos]."
                )

            ch = barrel_key(word)
            grouped.setdefault(ch, []).append((str(wid), posting))

        # Invalidate metadata before changing any barrel.
        meta_path = os.path.join(self.folder, "barrels_meta.json")
        if os.path.exists(meta_path):
            os.remove(meta_path)

        for ch, items in grouped.items():
            with self._locks[ch]:
                data = dict(self._load(ch))

                for wid, posting in items:
                    old_postings = data.get(wid, [])

                    # New document IDs must be appended in increasing order.
                    if old_postings and doc_id <= old_postings[-4]:
                        raise ValueError(
                            f"doc_id {doc_id} must be greater than the last "
                            f"doc_id for word ID {wid}"
                        )

                    data[wid] = old_postings + [doc_id] + list(posting)

                self._write_atomic(ch, data)
                self._cache_put(ch, data)

    def get_postings(self, word, word_id):
        """Return the flat postings list for one word."""
        return self._load(barrel_key(word)).get(str(word_id))

    def get_postings_by_ids(self, word_ids, id_to_word):
        """Return postings keyed by word ID, as required by search.lookup."""
        barrel_of = {}

        for wid in word_ids:
            word = id_to_word.get(str(wid))
            if word is None:
                raise KeyError(f"Word ID {wid} is not in id_to_word")

            barrel_of[wid] = barrel_key(word)

        # Load only the barrels needed by this query.
        loaded = {
            ch: self._load(ch)
            for ch in set(barrel_of.values())
        }

        result = {}
        for wid in word_ids:
            postings = loaded[barrel_of[wid]].get(str(wid))
            if postings is not None:
                result[wid] = postings

        return result

    def get_postings_multi(self, terms, lexicon):
        """Return postings keyed by term, for demos or direct term lookups."""
        needed = {barrel_key(word) for word in terms}
        loaded = {ch: self._load(ch) for ch in needed}

        result = {}
        for word in terms:
            info = lexicon.get(word)
            if info is None:
                continue

            word_id = info[0] if isinstance(info, list) else info
            postings = loaded[barrel_key(word)].get(str(word_id))

            if postings is not None:
                result[word] = postings

        return result
