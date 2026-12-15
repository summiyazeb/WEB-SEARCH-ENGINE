"""
GameLens - Flask backend that connects the search-engine modules in src/ to the web page in static/.

Run:   python app.py        then open http://127.0.0.1:5000

On the first start it builds the Lexicon, Forward Index, Inverted Index, Barrels and the
autocomplete word list from DATASET (about a second for the 400-review sample).
"""
import os
import sys
import re
import json
import time
import heapq
import html
import threading
from bisect import bisect_left

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)                      # dynamic_add.py saves to a relative "index_data/" path
sys.path.insert(0, ROOT)

# nltk is a normal dependency. The shim is only a stand-in for machines where it can't be installed.
try:
    import nltk  # noqa: F401
except ImportError:
    sys.path.insert(0, os.path.join(ROOT, "sandbox_shims"))

from flask import Flask, jsonify, request, send_from_directory

from src.preprocessing import WORD_PATTERN, stem_word, normalize_record
from src.lexicon import build_lexicon, load_lexicon
from src.forward_index import build_forward_index, iter_forward_index, file_fingerprint
from src.inverted_index import build_inverted_index
from src.barrels import BarrelStore, barrels_are_current
from src.search import lookup
from src.ranking import rank_documents
from src.autocomplete import Autocomplete
from src.dynamic_add import add_new_document

try:                                # needs gensim + a one-time GloVe download
    from src.semantic import expand_query, word_vectors
    SEMANTIC = word_vectors is not None
except Exception:                   # gensim not installed
    expand_query, SEMANTIC = None, False

DATASET = os.environ.get("DATASET", os.path.join("data", "sample_dataset.jsonl"))
INDEX = "index_data"
LEX = os.path.join(INDEX, "lexicon.json")
FWD = os.path.join(INDEX, "forward_index.jsonl")
FWD_META = os.path.join(INDEX, "forward_meta.json")
INV = os.path.join(INDEX, "inverted_index.jsonl")
INV_META = os.path.join(INDEX, "inverted_meta.json")
BARRELS = os.path.join(INDEX, "barrels")
AC_PATH = os.path.join(INDEX, "autocomplete.json")
STAMP = os.path.join(INDEX, "source.sha")
NEW_DOCS = os.path.join(INDEX, "new_documents.jsonl")

lock = threading.RLock()


# ----------------------------------------------------------------- start-up
class Engine:
    def __init__(self):
        os.makedirs(INDEX, exist_ok=True)
        sha = file_fingerprint(DATASET)
        files = [LEX, FWD, FWD_META, INV, INV_META, AC_PATH]
        stamp = open(STAMP).read() if os.path.exists(STAMP) else ""
        if stamp != sha or not all(os.path.exists(f) for f in files):
            print("Building indexes from", DATASET)
            t = time.time()
            lex = build_lexicon(DATASET, LEX)
            build_forward_index(DATASET, lex, LEX, FWD, FWD_META)
            build_inverted_index(FWD, lex, LEX, INV, INV_META)
            if os.path.exists(os.path.join(BARRELS, "barrels_meta.json")):
                os.remove(os.path.join(BARRELS, "barrels_meta.json"))
            if os.path.exists(NEW_DOCS):
                os.remove(NEW_DOCS)          # new reviews belonged to the old dataset
            open(STAMP, "w").write(sha)
            if os.path.exists(AC_PATH):
                os.remove(AC_PATH)
            print("Indexes built in %.1fs" % (time.time() - t))

        self.lexicon = load_lexicon(LEX)
        self.id_to_word = {str(v[0]): k for k, v in self.lexicon.items()}

        # Reviews added while running are not in the saved barrels_meta, so the barrels are
        # rebuilt from the inverted index and the added reviews are replayed below.
        if not barrels_are_current(INV, LEX, BARRELS):
            BarrelStore(BARRELS, create=True).build_from_jsonl(INV, LEX, self.id_to_word)
        self.store = BarrelStore(BARRELS)

        self.ac = Autocomplete(AC_PATH, lexicon=self.lexicon, min_count=2)
        if not self.ac.is_current(sha):
            self.ac.build(DATASET, sha)
        self.ac.load()

        # doc_table: {doc_id: (doc_len, rating, votes, timestamp, byte offset in the dataset)}
        offsets, pos = {}, 0
        with open(DATASET, "rb") as f:
            for line in f:
                if line.strip():
                    try:
                        offsets[int(json.loads(line)["doc_id"])] = pos
                    except (ValueError, KeyError):
                        pass
                pos += len(line)
        self.doc_table = {}
        for e in iter_forward_index(FWD):
            self.doc_table[e["doc_id"]] = (e["doc_len"], e["rating"], e["helpful_vote"],
                                           e["timestamp"], offsets.get(e["doc_id"], -1))
        self.total_len = sum(r[0] for r in self.doc_table.values())
        self.new_docs = {}
        self._replay_new_docs()
        self._stem_surface = {}
        print("Ready: %d reviews, %d words, semantic=%s" % (len(self.doc_table), len(self.lexicon), SEMANTIC))

    def _replay_new_docs(self):
        if not os.path.exists(NEW_DOCS):
            return
        with open(NEW_DOCS, encoding="utf-8") as f:
            recs = [json.loads(l) for l in f if l.strip()]
        os.remove(NEW_DOCS)                  # add_new_document writes the file again
        for r in recs:
            self._add(r["doc_id"], r["title"], r["text"], r["rating"], r["helpful_vote"], r["timestamp"])

    def _add(self, doc_id, title, text, rating, votes, ts):
        before = len(self.lexicon)
        add_new_document(doc_id, title, text, rating, votes, ts,
                         self.lexicon, self.id_to_word, self.store, self.doc_table)
        self.total_len += self.doc_table[doc_id][0]
        self.new_docs[doc_id] = {"doc_id": doc_id, "title": title, "text": text, "rating": rating,
                                 "helpful_vote": votes, "timestamp": ts}
        self.ac.add_text(title + " " + text)
        return len(self.lexicon) - before

    # ------------------------------------------------------------- reading reviews
    def record(self, doc_id):
        row = self.doc_table.get(doc_id)
        if row is None:
            return None
        if row[4] < 0:
            return self.new_docs.get(doc_id)
        with open(DATASET, "rb") as f:
            f.seek(row[4])
            return json.loads(f.readline().decode("utf-8"))

    def surface_for(self, stem):
        """A readable word for a stem ('batteri' -> 'battery'), taken from the autocomplete list."""
        if stem not in self._stem_surface:
            best, best_c = stem, -1
            i = bisect_left(self.ac.words, stem[:3])
            while i < len(self.ac.words) and self.ac.words[i].startswith(stem[:3]):
                if stem_word(self.ac.words[i]) == stem and self.ac.counts[i] > best_c:
                    best, best_c = self.ac.words[i], self.ac.counts[i]
                i += 1
            self._stem_surface[stem] = best
        return self._stem_surface[stem]


E = None
TOKEN = re.compile(WORD_PATTERN.pattern, re.I)


def clean(text, keep_breaks=False):
    text = re.sub(r"<br\s*/?>", "\n" if keep_breaks else " ", text, flags=re.I)
    text = html.unescape(text)
    if keep_breaks:
        text = re.sub(r"[ \t]+", " ", text)
        return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()
    return re.sub(r"\s+", " ", text).strip()


def segments(text, hit_stems, window=None):
    """Split text into [{t, hit}] pieces; words whose stem is in hit_stems are hits."""
    hits = []
    for m in TOKEN.finditer(text):
        w = m.group(0).strip("'").lower()
        if w and stem_word(w) in hit_stems:
            hits.append((m.start(), m.end()))
    start, end = 0, len(text)
    if window:
        start = max(0, (hits[0][0] if hits else 0) - 70)
        if start:
            sp = text.find(" ", start)
            start = sp + 1 if 0 <= sp < start + 25 else start
        end = min(len(text), start + window)
        if end < len(text):
            sp = text.rfind(" ", start, end)
            end = sp if sp > start + window // 2 else end
    out, pos = [], start
    if start:
        out.append({"t": "…", "hit": False})
    for a, b in hits:
        if b <= start or a >= end:
            continue
        if a > pos:
            out.append({"t": text[pos:a], "hit": False})
        out.append({"t": text[a:b], "hit": True})
        pos = b
    if pos < end:
        out.append({"t": text[pos:end].rstrip(",.;:- ") if end < len(text) else text[pos:end], "hit": False})
    if end < len(text):
        out.append({"t": "…", "hit": False})
    return out


def card(doc_id, hit_stems=None, snippet_len=240):
    rec = E.record(doc_id)
    row = E.doc_table[doc_id]
    text = clean(rec["text"])
    return {
        "doc_id": doc_id,
        "title": clean(rec.get("title", "")) or "(no title)",
        "rating": row[1], "votes": row[2], "timestamp": row[3],
        "snippet": segments(text, hit_stems or set(), snippet_len),
        "words": row[0],
        "added": row[4] < 0,
    }


# ----------------------------------------------------------------- search
def get_postings(ids):
    return E.store.get_postings_by_ids(ids, E.id_to_word)


def tf_in(flat, doc_id):
    docs = flat[0::4]
    i = bisect_left(docs, doc_id)
    if i < len(docs) and docs[i] == doc_id:
        return flat[4 * i + 1], flat[4 * i + 2]
    return 0, 0


def run_search(q, semantic, offset, limit):
    t0 = time.perf_counter()
    surface = [w for w in (x.strip("'") for x in TOKEN.findall(q)) if w]
    stems = [stem_word(w.lower()) for w in surface]
    out = {"query": q, "words": surface, "missing": [], "didyoumean": [], "total": 0,
           "results": [], "similar": [], "semantic_used": False}
    if not stems:
        return out

    res = lookup(q, E.lexicon, get_postings)
    if res["missing"]:
        gone = set(res["missing"])
        out["missing"] = [w for w, s in zip(surface, stems) if s in gone]
        for w in out["missing"]:
            out["didyoumean"] += [x for x in E.ac.fuzzy_word(w.lower()) if x not in out["didyoumean"]]
        out["took_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return out

    uniq = list(dict.fromkeys(stems))
    ids = [E.lexicon[s][0] for s in uniq]
    n_docs = len(E.doc_table)
    avg_len = E.total_len / max(n_docs, 1)
    ranked = rank_documents(res["doc_ids"], ids, res["postings"], E.doc_table, n_docs, avg_len)
    entries = [(d, sc, None) for d, sc in ranked]

    # Semantic search: reviews that contain a similar word but not all the typed words.
    if semantic and SEMANTIC and expand_query:
        syns = [s for s in expand_query(q) if s in E.lexicon and s not in uniq]
        out["similar"] = [E.surface_for(s) for s in syns]
        out["semantic_used"] = True
        have = {d for d, _, _ in entries}
        best = {}
        for s in syns:
            wid = E.lexicon[s][0]
            flat = get_postings([wid]).get(wid)
            if not flat:
                continue
            docs = sorted(set(flat[0::4]) - have)
            if not docs:
                continue
            for d, sc in rank_documents(docs, [wid], {wid: flat}, E.doc_table, n_docs, avg_len):
                if d not in best or sc > best[d][0]:
                    best[d] = (sc, s)
        entries += [(d, sc, s) for d, (sc, s) in sorted(best.items(), key=lambda kv: -kv[1][0])]

    out["total"] = len(entries)
    page = entries[offset:offset + limit]
    postings = res["postings"]
    for d, score, via in page:
        hl = set(uniq) if via is None else {via}
        c = card(d, hl)
        c["score"] = round(score, 2)
        if via is None:
            c["matched"] = []
            for w, s in zip(dict.fromkeys(surface), uniq):
                tf, in_title = tf_in(postings[E.lexicon[s][0]], d)
                c["matched"].append({"word": w, "tf": tf, "in_title": bool(in_title)})
            c["in_title"] = any(m["in_title"] for m in c["matched"])
        else:
            c["similar_word"] = E.surface_for(via)
        out["results"].append(c)
    out["took_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


# ----------------------------------------------------------------- web app
app = Flask(__name__, static_folder="static", static_url_path="")


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/api/status")
def status():
    popular = []
    for w in ("controller", "headset", "story", "multiplayer", "graphics", "battery", "price", "glitch"):
        got = E.ac.complete_word(w, 1)
        if got and got[0][0] == w:
            popular.append({"word": w, "count": got[0][1]})
    return jsonify(num_docs=len(E.doc_table), vocab=len(E.lexicon), semantic=SEMANTIC, popular=popular)


@app.get("/api/suggest")
def suggest():
    q = request.args.get("q", "")
    t0 = time.perf_counter()
    items = E.ac.suggest(q, limit=8)
    return jsonify(items=items, took_ms=round((time.perf_counter() - t0) * 1000, 2))


@app.get("/api/search")
def search():
    q = request.args.get("q", "").strip()
    sem = request.args.get("semantic") == "1"
    off = max(0, int(request.args.get("offset", 0)))
    lim = min(50, max(1, int(request.args.get("limit", 10))))
    with lock:
        return jsonify(run_search(q, sem, off, lim))


@app.get("/api/top")
def top():
    lim = min(20, max(1, int(request.args.get("limit", 5))))
    best = heapq.nlargest(lim, E.doc_table.items(), key=lambda kv: (kv[1][2], kv[1][3]))
    return jsonify(results=[card(d) for d, _ in best])


@app.get("/api/review/<int:doc_id>")
def review(doc_id):
    rec = E.record(doc_id)
    if rec is None:
        return jsonify(error="Review not found"), 404
    q = request.args.get("q", "")
    stems = {stem_word(w.strip("'").lower()) for w in TOKEN.findall(q) if w.strip("'")}
    row = E.doc_table[doc_id]
    return jsonify(doc_id=doc_id, title=clean(rec.get("title", "")) or "(no title)", rating=row[1], votes=row[2],
                   timestamp=row[3], words=row[0], added=row[4] < 0,
                   text=segments(clean(rec["text"], keep_breaks=True), stems))


@app.post("/api/add")
def add():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    text = str(data.get("text", "")).strip()
    try:
        rating = float(data.get("rating", 0))
    except (TypeError, ValueError):
        rating = 0
    if not title:
        return jsonify(error="Please add a headline."), 400
    if len(WORD_PATTERN.findall(text.lower())) < 10:
        return jsonify(error="The review needs at least 10 words."), 400
    if not 1 <= rating <= 5:
        return jsonify(error="Choose a rating from 1 to 5."), 400
    with lock:
        doc_id = max(E.doc_table) + 1
        rec = normalize_record({"title": title, "text": text, "rating": rating, "helpful_vote": 0,
                                "timestamp": int(time.time() * 1000)}, doc_id=doc_id)
        new_words = E._add(doc_id, rec["title"], rec["text"], rec["rating"], 0, rec["timestamp"])
    return jsonify(doc_id=doc_id, words=E.doc_table[doc_id][0], new_words=new_words, num_docs=len(E.doc_table))


E = Engine()

if __name__ == "__main__":
    # Hugging Face Spaces uses port 7860
    port = int(os.environ.get("PORT", 7860))
    app.run(host="0.0.0.0", port=port, threaded=True)
