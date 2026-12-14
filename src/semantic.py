import gensim.downloader as api
from src.preprocessing import stem_word

# Load a pre-trained GloVe model (50MB). Automatically downloads on the first run.
try:
    word_vectors = api.load("glove-wiki-gigaword-50")
except Exception:
    # Fallback to an empty model if the download fails to prevent crashes.
    word_vectors = None

def expand_query(query):
    """
    Takes a search query, finds synonyms using pre-trained embeddings, and returns a list of words.
    Example: "glitch" -> ["glitch", "bug", "error"]
    """
    # Return normal split words if the model failed to load
    if not word_vectors:
        return query.lower().split()
        
    # Split the query into separate words
    words = query.lower().split()
    
    # Use a set to automatically remove duplicate words
    expanded_words = set(words)
    
    # Iterates through every word in the query
    for w in words:
        # Checks if the word exists in the pre-trained embedding model
        if w in word_vectors:
            try:
                # Finds the top 2 most similar words based on cosine similarity
                similar_words = word_vectors.most_similar(w, topn=2)
                
                # Iterates through the synonyms and adds them to the expanded list
                for synonym, score in similar_words:
                    # The lexicon stores stemmed words (e.g., "batteri" instead of "battery").
                    # The synonym must also be stemmed before adding it.
                    stemmed_synonym = stem_word(synonym)
                    expanded_words.add(stemmed_synonym)
            except Exception:
                pass # Skips the word if an error occurs
                
    # Converts the set back to a list and returns it
    return list(expanded_words)
