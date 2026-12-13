import math
import time

from .preprocessing import tokenize
from .lexicon import load_lexicon
from .forward_index import load_meta
from .doc_table import load_doc_table, read_documents
from .barrels import BarrelStore, LETTERS, barrels_are_current
from .ranking import rank_documents


# ---------------- BASIC SEARCH ----------------

def lookup(query, lexicon, get_postings):
    """
    Find documents that contain ALL words of the query.

    get_postings(word_ids) returns {word_id: flat_postings}.

    Returns:
        words: query tokens
        missing: words not found in the Lexicon
        doc_ids: sorted IDs of matching documents
        postings: postings kept for ranking
    """

    # Convert the query into tokens
    words = tokenize(query)

    # Prepare the result
    result = {
        "words": words,
        "missing": [],
        "doc_ids": [],
        "postings": {}
    }

    # Return empty results for an empty query
    if not words:
        return result

    # Remove repeated words while keeping their order
    unique_words = list(dict.fromkeys(words))

    # Find words that are not in the Lexicon
    missing = [word for word in unique_words if word not in lexicon]

    # Stop if any query word is missing
    if missing:
        result["missing"] = missing
        return result

    # Process the word with the lowest document frequency first
    unique_words.sort(key=lambda word: lexicon[word][1])

    # Get the word IDs from the Lexicon
    word_ids = [lexicon[word][0] for word in unique_words]

    # Retrieve postings for all query words
    postings = get_postings(word_ids)
    result["postings"] = postings

    matches = None

    # Find documents containing every query word
    for word_id in word_ids:

        # Get the flat posting list for this word
        flat = postings.get(word_id)

        # Stop if no postings are found
        if not flat:
            return result

        # Extract document IDs from the posting list
        docs = set(flat[0::4])

        # Intersect the document IDs
        matches = docs if matches is None else matches & docs

        # Stop early if no documents match
        if not matches:
            return result

    # Store matching document IDs in sorted order
    result["doc_ids"] = sorted(matches)

    return result


# ---------------- SEARCH ENGINE ----------------

HEAVY_BARRELS = ("a", "b", "c", "s", "t","d", "r", "w", "i", "m", "o", "p", "f")   # the slowest barrels to load, kept ready at startup
MAX_PAGE_SIZE = 50                          # most results one page can hold
SNIPPET_LENGTH = 200                        # characters of review text shown in a result


def make_snippet(text, length=SNIPPET_LENGTH):
    """Return the start of a review, cut at the end of a word when possible."""

    # turn every run of spaces, tabs and new lines into one space
    text = " ".join(text.split())ss

    # a short review is shown completely
    if len(text) <= length:
        return text

    cut = text[:length]

    # cut at the last space, but only if it is in the second half
    # otherwise the snippet would be tiny, so cut at exactly length characters
    space = cut.rfind(" ")
    if space >= length // 2:
        cut = cut[:space]

    return cut + "..."


def preload_barrels(store, letters):
    """Read some barrels into memory now, so the first search does not wait for them."""

    # use the public method if BarrelStore has it, otherwise the internal loader
    if hasattr(store, "preload"):
        store.preload(letters)
    else:
        for ch in letters:
            store._load(ch)


class SearchEngine:
    """Loads everything once, then answers searches quickly."""

    def __init__(
        self,
        source_path,
        lexicon_path,
        meta_path,
        doc_table_path,
        barrel_dir,
        inverted_path,                       # required, so the freshness check cannot be skipped
        preload=HEAVY_BARRELS,
        cache_size=len(LETTERS),
    ):
        start = time.perf_counter()

        # check the settings before loading anything
        preload = tuple(dict.fromkeys(preload))          # remove repeated letters
        bad_letters = [ch for ch in preload if ch not in LETTERS]
        if bad_letters:
            raise ValueError(f"unknown barrels to preload: {bad_letters}")
        if cache_size < len(preload):
            raise ValueError("cache_size is smaller than the number of preloaded barrels")

        # the barrels must have been built from this lexicon and this inverted index
        if not barrels_are_current(inverted_path, lexicon_path, barrel_dir):
            raise RuntimeError("the barrels are missing or out of date, build them first")

        self.source_path = source_path

        # the lexicon: {word: [word_id, df]}
        self.lexicon = load_lexicon(lexicon_path)

        # review count and average length, ranking needs both
        meta = load_meta(meta_path)
        self.num_docs = meta["num_docs"]
        self.avg_doc_len = meta["avg_doc_len"]

        # length, rating, votes, time and file position of every review
        self.doc_table = load_doc_table(doc_table_path)
        if len(self.doc_table) != self.num_docs:
            raise ValueError(
                f"the document table has {len(self.doc_table)} reviews but the "
                f"forward index has {self.num_docs}, rebuild the document table"
            )

        # the barrel store needs word_id -> word, because a barrel is chosen by the first letter
        self.id_to_word = {str(info[0]): word for word, info in self.lexicon.items()}

        # barrels are only opened here, nothing is read yet
        self.store = BarrelStore(barrel_dir, cache_size=cache_size, create=False)

        # read the heavy barrels now, so no search pays for them
        preload_barrels(self.store, preload)

        self.startup_seconds = time.perf_counter() - start

    def _response(self, query, result, total, page, page_size, items, started, timings):
        """Put everything the web page needs into one dictionary."""
        return {
            "query": query,
            "words": result["words"],
            "missing": result["missing"],        # words that are not in the dataset at all
            "total": total,                      # how many reviews match
            "page": page,
            "page_size": page_size,
            "total_pages": math.ceil(total / page_size),
            "results": items,
            "time_ms": round((time.perf_counter() - started) * 1000, 1),
            "timings": {name: round(value, 1) for name, value in timings.items()},
        }

    def search(self, query, page=1, page_size=10):
        """Find the reviews that contain every word of the query, best first.
        Returns one page of results."""

        # check what the caller gave us (type(...) is int also rejects True and False)
        if not isinstance(query, str):
            raise TypeError("query must be text")
        if type(page) is not int or page < 1:
            raise ValueError("page must be a whole number, 1 or bigger")
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError(f"page_size must be a whole number from 1 to {MAX_PAGE_SIZE}")

        started = time.perf_counter()
        timings = {"barrels_ms": 0.0, "match_ms": 0.0, "rank_ms": 0.0, "read_ms": 0.0}

        # wrap the barrel reading in a stopwatch, so we can see where the time goes
        def get_postings(word_ids):
            t = time.perf_counter()
            found = self.store.get_postings_by_ids(word_ids, self.id_to_word)
            timings["barrels_ms"] = (time.perf_counter() - t) * 1000
            return found

        # step 1: find the reviews that contain every word
        result = lookup(query, self.lexicon, get_postings)
        lookup_ms = (time.perf_counter() - started) * 1000
        timings["match_ms"] = lookup_ms - timings["barrels_ms"]    # tokenizing and intersecting

        doc_ids = result["doc_ids"]
        total = len(doc_ids)
        first = (page - 1) * page_size            # position of the first result on this page

        # nothing matches, or the page is past the last result
        if first >= total:
            return self._response(query, result, total, page, page_size, [], started, timings)

        # step 2: rank, we only need the best (first + page_size) reviews
        t = time.perf_counter()
        word_ids = [self.lexicon[w][0] for w in dict.fromkeys(result["words"])]
        ranked = rank_documents(
            doc_ids,
            word_ids,
            result["postings"],
            self.doc_table,
            self.num_docs,
            self.avg_doc_len,
            limit=first + page_size,
        )
        page_ranked = ranked[first:first + page_size]
        timings["rank_ms"] = (time.perf_counter() - t) * 1000

        # step 3: read the title and text of the reviews on this page only
        t = time.perf_counter()
        reviews = read_documents(
            self.source_path, self.doc_table, [doc_id for doc_id, _ in page_ranked]
        )
        timings["read_ms"] = (time.perf_counter() - t) * 1000

        # step 4: one dictionary per result
        items = []
        for (doc_id, score), review in zip(page_ranked, reviews):
            items.append({
                "doc_id": doc_id,
                "score": round(score, 4),
                "title": review["title"],
                "snippet": make_snippet(review["text"]),
                "rating": review["rating"],
                "helpful_vote": review["helpful_vote"],
                "timestamp": review["timestamp"],
            })

        return self._response(query, result, total, page, page_size, items, started, timings)