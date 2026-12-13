import math
import operator
from bisect import bisect_left
from heapq import nsmallest
from itertools import islice


# ---------- settings of the score (starting values, they can be tuned) ----------
K1 = 1.2                # how fast extra occurrences of a word stop adding score
B = 0.75                # how much a long review is punished (0 = not at all)
TITLE_WEIGHT = 1.0      # extra score when the word is in the title
POSITION_WEIGHT = 0.3   # extra score when the word appears early in the text
POSITION_SCALE = 20     # a word at position 20 gets half of the position bonus
VOTE_WEIGHT = 0.2       # how much helpful votes can raise the final score
RATING_WEIGHT = 0.05    # how much the star rating can raise the final score
VOTE_CAP = 100          # votes above this count the same, so one review cannot dominate

# the quality factor is always between 1 and 1 + VOTE_WEIGHT + RATING_WEIGHT (1.25 now)
# so a review can only pass another one if its text score is at least 1/1.25 (80%) of it

MAX_VOTE_LOG = math.log1p(VOTE_CAP)


def idf(num_docs, df):
    """How rare a word is: high for rare words, close to zero for very common ones."""
    return math.log(1 + (num_docs - df + 0.5) / (df + 0.5))


def quality_factor(rating, votes):
    """A number from 1.0 to 1.25 that lifts helpful and well rated reviews."""
    # log makes the first votes count more than the hundredth
    vote_part = min(math.log1p(max(votes, 0)), MAX_VOTE_LOG) / MAX_VOTE_LOG

    # turn the 1 to 5 stars into a number from 0 to 1
    rating_part = min(max((rating - 1) / 4, 0.0), 1.0)

    return 1 + VOTE_WEIGHT * vote_part + RATING_WEIGHT * rating_part


def check_postings(word_id, flat, num_docs):
    """Return the doc ids of one word, or raise an error if its postings look wrong."""
    if flat is None:
        raise ValueError(f"no postings for word id {word_id}")

    # every posting is 4 numbers: doc_id, tf, in_title, first_pos
    if len(flat) == 0 or len(flat) % 4 != 0:
        raise ValueError(f"postings of word {word_id} are not groups of 4 numbers")

    docs = flat[0::4]

    # a word cannot be in more reviews than there are reviews
    if len(docs) > num_docs:
        raise ValueError(f"word {word_id} has {len(docs)} postings but there are only {num_docs} reviews")

    # doc ids must go up, the binary search below depends on it
    if not all(map(operator.lt, docs, islice(docs, 1, None))):
        raise ValueError(f"doc ids of word {word_id} are not in increasing order")

    return docs


def rank_documents(doc_ids, word_ids, postings, doc_table, num_docs, avg_doc_len, limit=None):
    """Score the matching reviews and return [(doc_id, score), ...], best first.

    doc_ids     : the matching reviews, sorted, no repeats
    word_ids    : one id for every unique query word
    postings    : {word_id: flat list [doc_id, tf, in_title, first_pos, ...]}
    doc_table   : {doc_id: (doc_len, rating, votes, timestamp, offset)}
    limit       : return only the best N reviews (faster for the first pages)
    """
    if not doc_ids:
        return []

    # check the input before doing any work
    if not word_ids:
        raise ValueError("word_ids is empty")
    if len(set(word_ids)) != len(word_ids):
        raise ValueError("word_ids has a repeated word, it would be counted twice")
    if num_docs <= 0 or avg_doc_len <= 0:
        raise ValueError("num_docs and avg_doc_len must be bigger than 0")
    if limit is not None and limit <= 0:
        raise ValueError("limit must be bigger than 0")
    if not all(map(operator.lt, doc_ids, islice(doc_ids, 1, None))):
        raise ValueError("doc_ids must be sorted and without repeats")

    # length factor, quality factor and length of every matching review, worked out once
    norms = {}
    quality = {}
    doc_lens = {}
    for doc_id in doc_ids:
        row = doc_table.get(doc_id)
        if row is None:
            raise KeyError(f"doc {doc_id} is not in the document table")
        if row[0] < 0:
            raise ValueError(f"doc {doc_id} has a negative length")
        doc_lens[doc_id] = row[0]
        norms[doc_id] = 1 - B + B * row[0] / avg_doc_len
        quality[doc_id] = quality_factor(row[1], row[2])

    # every review starts with a score of 0
    scores = dict.fromkeys(doc_ids, 0.0)

    for word_id in word_ids:
        flat = postings.get(word_id)
        docs = check_postings(word_id, flat, num_docs)
        weight = idf(num_docs, len(docs))      # rare words count more
        low = 0                                # matches are sorted, so the search only moves forward

        for doc_id in doc_ids:
            # find this review inside the postings of the word
            i = bisect_left(docs, doc_id, low)
            if i == len(docs) or docs[i] != doc_id:
                raise ValueError(f"doc {doc_id} is a match but is missing in the postings of word {word_id}")
            low = i

            base = 4 * i
            tf = flat[base + 1]                # how many times the word is in the text
            in_title = flat[base + 2]          # 1 if the word is in the title
            first_pos = flat[base + 3]         # where the word first appears, -1 if only in the title

            # a posting must make sense: no negative counts, and tf 0 means title only
            if (tf < 0 or first_pos < -1 or in_title not in (0, 1)
                    or (tf == 0) != (first_pos == -1) or (tf == 0 and in_title == 0)):
                raise ValueError(f"bad posting for doc {doc_id}, word {word_id}")

            # the first occurrence is at first_pos, so the other tf - 1 come after it
            # that means first_pos + tf can never be more than the review length
            if tf + first_pos > doc_lens[doc_id]:
                raise ValueError(
                    f"doc {doc_id}, word {word_id}: {tf} occurrences starting at position "
                    f"{first_pos} do not fit in a review of {doc_lens[doc_id]} words"
                )

            # more occurrences help, but less and less, and long reviews are punished
            tf_part = tf * (K1 + 1) / (tf + K1 * norms[doc_id])

            # words near the start of the text get a small bonus (none for title-only)
            position_part = 1 / (1 + first_pos / POSITION_SCALE) if tf > 0 else 0.0

            scores[doc_id] += weight * (tf_part + TITLE_WEIGHT * in_title + POSITION_WEIGHT * position_part)

    # final score = relevance times quality
    # sort key: best score first, then newest first, then smaller doc_id, so the order never changes
    entries = [(-(scores[d] * quality[d]), -doc_table[d][3], d) for d in doc_ids]

    # sorted() orders everything, nsmallest() only finds the best N
    chosen = sorted(entries) if limit is None else nsmallest(limit, entries)

    return [(doc_id, -negative) for negative, _, doc_id in chosen]