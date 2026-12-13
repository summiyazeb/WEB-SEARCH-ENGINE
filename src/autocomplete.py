#  WORD AUTOCOMPLETE
#
#  Goal: while the user is typing, suggest words they might mean.
#        Example:  "head"  ->  headset, headphones, headphone ...
#
#  The idea in 3 steps:
#    1. BUILD  : read every review once and count how many reviews
#                contain each word. Save the sorted list to a file.
#    2. LOAD   : read that file back into memory when the program starts.
#    3. SUGGEST: when the user types a prefix, jump to that place in the
#                sorted list (binary search) and return the most common
#                words that start with it.

import difflib                      # finds words with similar spelling
import heapq                        # gives us the "top N" items quickly
import json                         # saving/loading the word list
import os                           # file handling
from bisect import bisect_left      # binary search in a sorted list
from collections import Counter     # a dictionary that counts things

# These two come from your project's preprocessing.py:
#   iter_records  : reads the dataset, one clean review at a time
#   WORD_PATTERN  : regex that finds words (letters, digits, apostrophes)
#   stem_word     : cuts a word to its root ("running" -> "run")
from .preprocessing import iter_records, WORD_PATTERN, stem_word

def surface_words(text):
    """
    Return the real words found in a piece of text, in lowercase.
    "Surface" word = the word as people typed it (NOT stemmed).

    Why not stemmed? Your lexicon stores stems like "batteri".
    Nobody wants to see "batteri" as a suggestion, they want "battery".
    """
    out = []

    # WORD_PATTERN.findall returns every word-like piece of the text
    for w in WORD_PATTERN.findall(text.lower()):
        w = w.strip("'")            # remove apostrophes at the edges

        # Keep only words that are at least 2 characters long and
        # contain at least one letter (this removes junk like "5" or "'").
        if len(w) >= 2 and any(c.isalpha() for c in w):
            out.append(w)

    return out

class Autocomplete:
    def __init__(self, path, lexicon=None, min_count=2):
        """
        path      : file where the word list is saved
        lexicon   : your lexicon dictionary (optional). If given, we only
                    suggest words that can actually be searched.
        min_count : ignore words that appear in fewer than this many
                    reviews. This removes most typos and junk words.
        """
        self.path = path
        self.lexicon = lexicon
        self.min_count = min_count

        # These two lists work as a pair:
        #   words[i]  is a word,   counts[i]  is how many reviews contain it.
        # "words" is always SORTED A-Z, which is what makes fast search work.
        self.words = []
        self.counts = []

        # Words from reviews added while the program is running.
        # They are kept separate so we never have to re-sort the big list.
        self.extra = Counter()

    #  STEP 1: BUILD  (run once, or when the dataset changes)

    def build(self, dataset_path, source_sha=None):
        """Read the whole dataset, count the words, save them to a file."""

        # df = "document frequency": word -> number of reviews containing it
        df = Counter()

        # Go through the dataset one review at a time (saves memory)
        for record in iter_records(dataset_path):

            # set() so a word used 10 times in one review still counts once
            seen = set(surface_words(record["title"] + " " + record["text"]))

            # Add 1 to the counter of every word in this review
            df.update(seen)

        # Keep only words that appear in enough reviews, sorted A-Z
        kept = sorted(w for w, c in df.items() if c >= self.min_count)

        payload = {
            "source_sha256": source_sha,         # used to detect old files
            "words": kept,                       # sorted words
            "counts": [df[w] for w in kept],     # matching counts
        }

        # Safe saving: write to a temporary file first, then rename it.
        # If the program crashes while writing, the old file stays intact.
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, separators=(",", ":"))
        os.replace(tmp, self.path)

    def is_current(self, source_sha):
        """
        True if the saved file was built from the same dataset.
        (Lets you skip rebuilding when nothing changed.)
        """
        if not os.path.isfile(self.path):
            return False
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f).get("source_sha256") == source_sha
        except (OSError, ValueError):
            return False

    #  STEP 2: LOAD  (run every time the program starts)

    def load(self):
        """Read the saved word list back into memory."""
        with open(self.path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        self.words = payload["words"]
        self.counts = payload["counts"]

    #  Adding new reviews while the program runs

    def add_text(self, text):
        """Remember the words of a newly added review right away."""
        for w in set(surface_words(text)):
            self.extra[w] += 1

    #  STEP 3: SUGGEST

    def _searchable(self, word):
        """
        True if searching for this word would return something.
        We stem the word (like the search does) and check the lexicon.
        If no lexicon was given, every word is allowed.
        """
        return self.lexicon is None or stem_word(word) in self.lexicon

    def complete_word(self, prefix, limit=8):
        """
        Find the most common words that START WITH the prefix.
        Returns a list like [("headset", 36), ("headphones", 26), ...]
        """
        prefix = prefix.lower()
        if not prefix:
            return []

        found = {}      # word -> count, for words matching the prefix

        # Binary search
        # Because self.words is sorted, all words starting with "head"
        # sit next to each other. bisect_left jumps straight to the first
        # one instead of checking every word (much faster on big data).
        i = bisect_left(self.words, prefix)

        # Walk forward while the words still start with the prefix
        while i < len(self.words) and self.words[i].startswith(prefix):
            found[self.words[i]] = self.counts[i]
            i += 1

        # Also check words from reviews added at runtime (this list is
        # small, so a simple loop is fine).
        for w, c in self.extra.items():
            if w.startswith(prefix):
                found[w] = found.get(w, 0) + c

        # Pick the most popular words. Higher count wins; if two words
        # have the same count, the shorter one wins.
        # We take limit*3 first because some will be removed below.
        best = heapq.nlargest(
            limit * 3, found.items(), key=lambda kv: (kv[1], -len(kv[0]))
        )

        # Remove words that can't be searched, then cut down to the limit
        out = [(w, c) for w, c in best if self._searchable(w)]
        return out[:limit]

    def fuzzy_word(self, word, limit=5):
        """
        Spelling help. Used when NO word starts with what the user typed.
        "keybaord" -> ["keyboard", "keyboards"]
        """
        word = word.lower()
        if not word:
            return []

        # Only compare with words that start with the same letter and have
        # a similar length. This keeps it fast.
        pool = [w for w in self.words
                if w[0] == word[0] and abs(len(w) - len(word)) <= 2]
        pool += [w for w in self.extra
                 if w[0] == word[0] and abs(len(w) - len(word)) <= 2]

        # difflib finds the most similar spellings (cutoff 0.7 = 70% alike)
        return difflib.get_close_matches(word, pool, n=limit, cutoff=0.7)

    def suggest(self, query, limit=8):
        """
        MAIN FUNCTION. Give it what the user has typed so far.
        It completes the LAST word and keeps the earlier words.

            suggest("head")           -> "headset", "headphones", ...
            suggest("mechanical key") -> "mechanical keyboard", ...

        Returns a list of dictionaries:
            {"text": full suggested query, "word": the completed word,
             "count": number of reviews containing it}
        """
        # Nothing typed -> nothing to suggest
        if not query or not query.strip():
            return []

        # If the query ends with a space the user finished the word
        # ("wireless "), so there is nothing to complete.
        if query[-1].isspace():
            return []

        # Split at the last space:
        #   "mechanical key" -> head = "mechanical ", last = "key"
        head, _, last = query.rpartition(" ")
        head = head + " " if head else ""

        # Find words starting with the last piece
        matches = self.complete_word(last, limit)

        # If the user already typed a complete word ("keyboard"), hide that
        # exact word and show the others, unless it is the only choice.
        if len(matches) > 1:
            matches = [m for m in matches if m[0] != last.lower()] or matches

        # Normal case: put the earlier words back in front of each match
        if matches:
            return [{"text": head + w, "word": w, "count": c}
                    for w, c in matches]

        # Nothing starts with the typed text, so try spelling correction.
        # "fuzzy": True lets the website show "did you mean ...".
        return [{"text": head + w, "word": w, "count": 0, "fuzzy": True}
                for w in self.fuzzy_word(last, limit)]
