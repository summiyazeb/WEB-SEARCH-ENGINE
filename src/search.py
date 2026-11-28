
from .preprocessing import tokenize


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
