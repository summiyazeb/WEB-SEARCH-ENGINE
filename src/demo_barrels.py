
import os
import time
import json
import sys
import psutil

from src.barrels import BarrelStore, barrels_are_current
from src.search import lookup
from src.inverted_index import find_postings, iter_inverted_index

# --- DEFINE PATHS ---
INVERTED_PATH = "index_data/inverted_index.jsonl"
LEXICON_PATH = "index_data/lexicon.json"
BARREL_DIR = "index_data/barrels"
REBUILD = True 

# --- LOAD LEXICON ---
with open(LEXICON_PATH, "r", encoding="utf-8") as f:
    lexicon = json.load(f)

id_to_word = {str(info[0]): word for word, info in lexicon.items()}

# --- BUILD BARRELS ---
if REBUILD or not barrels_are_current(INVERTED_PATH, LEXICON_PATH, BARREL_DIR):
    print("Building barrels...")
    store = BarrelStore(BARREL_DIR, cache_size=27, create=True)
    store.build_from_jsonl(INVERTED_PATH, LEXICON_PATH, id_to_word)
else:
    print("Barrels are already up to date. Skipping build.")

store = BarrelStore(BARREL_DIR, cache_size=4, create=False)

# --- 1. Compare every barrel posting with the Inverted Index ---
total = 0
different = 0

for word_id, flat in iter_inverted_index(INVERTED_PATH):
    total += 1
    barrel_postings = store.get_postings_by_ids([word_id], id_to_word).get(word_id)
    if barrel_postings != flat:
        different += 1

print(f"\nPosting verification: {total:,} words compared")
print(f"Different postings: {different}")

# --- 2. Compare search results from both sources ---
def from_file(word_ids):
    return find_postings(INVERTED_PATH, word_ids)

queries = ["game", "great game", "the and game", "zzzznotaword"]

print("\nSearch verification")
print("-" * 78)
print(f"{'Query':20} {'Results':>10} {'Time':>12} {'Same as file':>16}")
print("-" * 78)

for query in queries:
    expected = lookup(query, lexicon, from_file)["doc_ids"]
    cold_store = BarrelStore(BARREL_DIR, cache_size=4, create=False)
    
    start = time.perf_counter()
    got = lookup(query, lexicon, lambda ids: cold_store.get_postings_by_ids(ids, id_to_word))["doc_ids"]
    elapsed = (time.perf_counter() - start) * 1000

    print(f"{query:20} {len(got):10,} {elapsed:9.1f} ms {str(got == expected):>16}")

# --- 3. Display memory usage ---
process = psutil.Process()
memory = process.memory_info().rss / (1024 * 1024)
print(f"\nCurrent memory usage: {memory:.0f} MB")

# --- 4. Display the sizes of all 27 barrel files ---
sizes = {
    filename[:-5]: round(os.path.getsize(os.path.join(BARREL_DIR, filename)) / 1e6, 2)
    for filename in sorted(os.listdir(BARREL_DIR))
    if filename.endswith(".json") and filename != "barrels_meta.json"
}
print("\nBarrel sizes (MB):")
print(sizes)
print(f"\nTotal barrel files: {len(sizes)}")
