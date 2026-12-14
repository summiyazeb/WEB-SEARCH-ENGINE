import os
import json
from src.preprocessing import analyze_document

def add_new_document(doc_id, title, text, rating, helpful_votes, timestamp, lexicon, id_to_word, store, doc_table):
    """
    Adds a new document dynamically without restarting the system.
    Updates the Lexicon, the Barrels, and the Document Table in memory.
    Returns the updated lexicon and doc_table.
    """
    
    # Formats the text to match the preprocessing requirements
    record = {
        "doc_id": doc_id,
        "title": title,
        "text": text,
        "rating": rating,
        "helpful_vote": helpful_votes,
        "timestamp": timestamp
    }
    
    # Calls analyze_document to extract word frequencies (tf, in_title, first_pos)
    stats, doc_len = analyze_document(record)
    
    # Finds the highest word ID currently in the lexicon to assign new ones
    highest_id = max([info[0] for info in lexicon.values()])
    next_id = highest_id + 1
    
    # Initializes a list to hold the (word_id, [tf, in_title, first_pos]) for the barrels
    words_to_add = []
    
    # Iterates through every word in the new document
    for term, values in stats.items():
        
        # Checks if this is a brand new word not yet in the lexicon
        if term not in lexicon:
            # Adds new word to lexicon: {word: [id, document_frequency]}
            lexicon[term] = [next_id, 1]
            # Updates the reverse dictionary
            id_to_word[str(next_id)] = term
            next_id += 1 # Increments ID for the next new word
        else:
            # Increases existing word's document frequency (DF) by 1
            lexicon[term][1] += 1
            
        # Retrieves the word ID for the current term
        word_id = lexicon[term][0]
        
        # Unpacks the stats: tf, in_title, first_pos
        tf, in_title, first_pos = values
        
        # Appends to the list required by the BarrelStore
        words_to_add.append((word_id, [tf, in_title, first_pos]))
        
    # Calls add_document_batch to update the barrel files dynamically on the hard drive
    store.add_document_batch(doc_id, words_to_add, id_to_word)
    
    # Updates the document table (used for ranking).
    # Uses -1 for offset because this document is not in the original dataset file.
    doc_table[doc_id] = (doc_len, rating, helpful_votes, timestamp, -1)
    
    # Defines the path for saving new documents
    new_doc_path = "index_data/new_documents.jsonl"
    
    # Creates the directory if it does not exist
    os.makedirs(os.path.dirname(new_doc_path), exist_ok=True)
    
    # Appends the new document data to the JSONL file for frontend display
    with open(new_doc_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, separators=(',', ':')) + "\n")
        
    return lexicon, doc_table
