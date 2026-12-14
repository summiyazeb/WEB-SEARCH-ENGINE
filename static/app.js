(() => {
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const view = $("#view"), form = $("#searchForm"), input = $("#q"), dd = $("#dropdown");
let status = { num_docs: 0, vocab: 0, semantic: false, popular: [] };
let searchToken = 0;

const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (url, opts) => {
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "Something went wrong");
  return j;
};
const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const fdate = ms => { const d = new Date(ms); return MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear(); };
const fnum = n => Number(n).toLocaleString();
const segs = a => a.map(s => s.hit ? `<mark>${esc(s.t)}</mark>` : esc(s.t)).join("");

/* ---------- recent searches (kept in this browser only) ---------- */
const recent = {
  get() { try { return JSON.parse(localStorage.getItem("gl_recent") || "[]"); } catch { return []; } },
  set(a) { try { localStorage.setItem("gl_recent", JSON.stringify(a.slice(0, 6))); } catch {} },
  add(q) { this.set([q, ...this.get().filter(x => x !== q)]); },
  remove(q) { this.set(this.get().filter(x => x !== q)); },
  clear() { this.set([]); }
};

/* ---------- shared pieces ---------- */
const ICON = {
  clock: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#A1A1A6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  search: c => `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="${c}" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>`,
  up: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg>',
  x: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  chat: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  back: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M12 19l-7-7 7-7"/></svg>'
};
const PAD = '<path d="M62 18h96c32 0 52 22 60 62 8 40 4 62-12 64-14 2-24-10-36-28-6-9-12-12-22-12H72c-10 0-16 3-22 12-12 18-22 30-36 28C-2 142-6 120 2 80 10 40 30 18 62 18z"/>';

const fixQ = (q, bad, good) => q.split(/\s+/).map(t => t.toLowerCase().replace(/^'+|'+$/g, "") === bad.toLowerCase() ? good : t).join(" ");

function card(p, q) {
  const link = `#/review/${p.doc_id}` + (q ? `?q=${encodeURIComponent(q)}` : "");
  const matched = (p.matched || []).map(m => `<span class="cnt">${esc(m.word)} ×${m.tf}</span>`).join("");
  const sim = p.similar_word ? `<span class="tag new">similar word: ${esc(p.similar_word)}</span>` : "";
  return `<article class="post">
    <div class="rail">${ICON.up}<b>${fnum(p.votes)}</b><span>helpful</span></div>
    <div class="pbody">
      <div class="meta">
        <span class="star ${p.rating <= 2 ? "low" : ""}">★ ${Number(p.rating).toFixed(1)}</span><span>·</span><span>${fdate(p.timestamp)}</span>
        ${p.added ? '<span class="tag new">added by you</span>' : ""}
        ${p.in_title ? '<span class="tag">word in title</span>' : ""}${sim}
        <span class="sp"></span>${matched}
      </div>
      <a class="ptitle" href="${link}">${esc(p.title)}</a>
      <p class="psnip">${segs(p.snippet)}</p>
      <a class="readbtn" href="${link}">${ICON.chat}Read full review</a>
    </div></article>`;
}

function sidebar(kind) {
  const r = recent.get();
  const recentHtml = r.length
    ? r.map(q => `<div class="rrow" data-q="${esc(q)}">${ICON.clock}<span class="t">${esc(q)}</span><button class="x" data-x="${esc(q)}" aria-label="Remove ${esc(q)} from history">${ICON.x}</button></div>`).join("")
    : '<div class="empty">Your searches will appear here.</div>';
  const pop = status.popular.map(p => `<button data-q="${esc(p.word)}">${esc(p.word)}</button>`).join("");
  const top = kind === "home"
    ? `<div class="scard about"><div class="banner"><svg width="92" height="62" viewBox="0 0 220 150" aria-hidden="true">${PAD.replace("<path", '<path fill="#F2F2F2" opacity=".9"')}<circle cx="160" cy="48" r="8" fill="#55555B"/><circle cx="178" cy="66" r="8" fill="#D4D4D8"/><circle cx="160" cy="84" r="8" fill="#55555B"/><circle cx="142" cy="66" r="8" fill="#D4D4D8"/></svg></div>
        <div class="ab"><div class="av"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#F2F2F2" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="11" rx="5"/><path d="M7 10v5M4.5 12.5h5"/></svg></div>
        <h2>About GameLens</h2><p>Search video game reviews. Results are ranked by how well they match, their star rating and how many people found them helpful.</p>
        <div class="stats"><div><b>${fnum(status.num_docs)}</b><span>reviews indexed</span></div><div><b>${fnum(status.vocab)}</b><span>searchable words</span></div></div></div></div>`
    : `<div class="scard rank"><div class="slabel">How results are ranked</div>
        <div class="it"><b>Word matches</b><span>How often and how early the word appears</span></div>
        <div class="it"><b>Word in title</b><span>Bonus when the headline has it</span></div>
        <div class="it"><b>Helpful votes</b><span>More votes lift a review a little</span></div>
        <div class="it"><b>Star rating</b><span>Well rated reviews get a small lift</span></div></div>`;
  return `<aside class="side">${top}
    <div class="scard"><div class="slabel"><span>Recent searches</span>${r.length ? '<button data-clear>Clear all</button>' : ""}</div>${recentHtml}</div>
    ${pop ? `<div class="scard"><div class="slabel">Popular searches</div><div class="pills">${pop}</div></div>` : ""}</aside>`;
}
function wireSidebar() {
  view.querySelectorAll("[data-q]").forEach(el => el.addEventListener("click", e => {
    if (e.target.closest("[data-x]")) return;
    go(el.dataset.q);
  }));
  view.querySelectorAll("[data-x]").forEach(b => b.addEventListener("click", e => { e.stopPropagation(); recent.remove(b.dataset.x); const y = scrollY; route(); scrollTo(0, y); }));
  const c = view.querySelector("[data-clear]"); if (c) c.addEventListener("click", () => { recent.clear(); route(); });
}

/* ---------- navigation ---------- */
function go(q, sem) {
  q = (q || "").trim(); if (!q) return;
  location.hash = `#/search?q=${encodeURIComponent(q)}` + (sem ? "&sem=1" : "");
}
function parse() {
  const [path, qs] = (location.hash.slice(1) || "/").split("?");
  return { path, params: new URLSearchParams(qs || "") };
}
async function route() {
  const { path, params } = parse();
  closeDropdown();
  scrollTo(0, 0);
  if (path === "/search") { input.value = params.get("q") || ""; return pageSearch(params.get("q") || "", params.get("sem") === "1"); }
  if (path.startsWith("/review/")) return pageReview(+path.split("/")[2], params.get("q") || "");
  if (path === "/add") return pageAdd();
  input.value = "";
  return pageHome();
}

/* ---------- home ---------- */
async function pageHome() {
  const g = (style, vb, body, extra) => `<svg style="${style}" viewBox="${vb}" ${extra}>${body}</svg>`;
  view.innerHTML = `
  <section class="hero">
    <div class="c1"></div><div class="c2"></div>
    ${g("right:40px;top:30px;width:250px;transform:rotate(-10deg);opacity:.9", "0 0 220 150", PAD + '<path d="M55 50v36M37 68h36"/><circle cx="160" cy="48" r="8"/><circle cx="178" cy="66" r="8"/><circle cx="160" cy="84" r="8"/><circle cx="142" cy="66" r="8"/>', 'fill="#4A1620" stroke="#B8606E"')}
    ${g("right:330px;top:78px;width:110px;transform:rotate(12deg);opacity:.55", "0 0 100 120", '<rect x="14" y="82" width="72" height="28" rx="10"/><path d="M50 82V40"/><circle cx="50" cy="28" r="18"/><circle cx="32" cy="96" r="4"/><circle cx="68" cy="96" r="4"/>', 'stroke="#A8505E"')}
    ${g("right:470px;top:20px;width:100px;transform:rotate(-8deg);opacity:.45", "0 0 100 110", '<path d="M10 100V45C10 22 28 8 50 8s40 14 40 37v55l-13-11-13 11-14-11-14 11-13-11z"/><circle cx="36" cy="45" r="7"/><circle cx="64" cy="45" r="7"/>', 'stroke="#8E3E4B"')}
    ${g("right:560px;top:112px;width:120px;transform:rotate(8deg);opacity:.35", "0 0 100 100", '<path d="M28 12h44v28c0 16-10 26-22 26S28 56 28 40z"/><path d="M28 18H14c0 14 6 22 16 24M72 18h14c0 14-6 22-16 24"/><path d="M50 66v14M32 90h36M38 80h24"/>', 'stroke="#8E3E4B"')}
    ${g("right:300px;top:8px;width:84px;transform:rotate(16deg);opacity:.4", "0 0 100 100", '<rect x="10" y="10" width="80" height="80" rx="16"/><circle cx="32" cy="32" r="5"/><circle cx="68" cy="32" r="5"/><circle cx="50" cy="50" r="5"/><circle cx="32" cy="68" r="5"/><circle cx="68" cy="68" r="5"/>', 'stroke="#A8505E"')}
    <div class="in"><span class="eyebrow">Video game reviews</span><h1>Find out what players really think.</h1>
      <div class="try"><span>Try</span>${(status.popular.slice(0, 4).map(p => p.word)).map(w => `<button data-q="${esc(w)}">${esc(w)}</button>`).join("")}</div></div>
  </section>
  <div class="layout"><div class="feed"><div class="title-row"><h1>Most helpful reviews</h1><small>Search above to find reviews on any topic</small></div><div id="list"><div class="skel"></div></div></div>${sidebar("home")}</div>`;
  wireSidebar();
  view.querySelectorAll(".try [data-q]").forEach(b => b.addEventListener("click", () => go(b.dataset.q)));
  try {
    const r = await api("/api/top?limit=5");
    $("#list").outerHTML = `<div class="feed" style="gap:14px">${r.results.map(p => card(p, "")).join("")}</div>`;
  } catch (e) { $("#list").innerHTML = `<div class="box"><p>${esc(e.message)}</p></div>`; }
}

/* ---------- results ---------- */
async function pageSearch(q, sem) {
  if (!q.trim()) return pageHome();
  const my = ++searchToken;
  view.innerHTML = `<div class="layout"><div class="feed"><div class="title-row"><h1>Results for <em>“${esc(q)}”</em></h1><small>searching…</small></div><div class="skel"></div><div class="skel"></div><div class="skel"></div></div>${sidebar("results")}</div>`;
  wireSidebar();
  let r, shown = 0;
  const fetchPage = off => api(`/api/search?q=${encodeURIComponent(q)}&offset=${off}&limit=10` + (sem ? "&semantic=1" : ""));
  try { r = await fetchPage(0); } catch (e) { view.innerHTML = `<div class="box"><p>${esc(e.message)}</p></div>`; return; }
  if (my !== searchToken) return;
  recent.add(q);
  const semBtn = `<button class="toggle ${sem ? "on" : ""}" id="sem" ${status.semantic ? "" : 'disabled title="Semantic search is off: install gensim to turn it on"'}><span class="knob"></span>Include similar words</button>`;

  if (r.missing.length) {
    const words = r.missing.map(w => `<b>“${esc(w)}”</b>`).join(", ");
    view.innerHTML = `<div class="layout"><div class="feed">
      <div class="title-row"><h1>No reviews for <em>“${esc(q)}”</em></h1><small>${r.took_ms} ms</small></div>
      <div class="box">${r.didyoumean.length ? `<div class="k">Did you mean</div><div class="dym">${r.didyoumean.map(w => `<button data-q="${esc(fixQ(q, r.missing[0], w))}">${esc(w)}</button>`).join("")}</div>` : ""}
      <p>${words} ${r.missing.length > 1 ? "aren’t" : "isn’t"} in any review. A search only returns reviews that contain every word you type, so one unknown word means no results. ${r.didyoumean.length ? "Try a spelling above, or remove the word." : "Try a different spelling, or remove the word."}</p></div>
    </div>${sidebar("results")}</div>`;
    wireSidebar(); view.querySelectorAll(".dym [data-q]").forEach(b => b.addEventListener("click", () => go(b.dataset.q)));
    return;
  }
  if (!r.total) {
    view.innerHTML = `<div class="layout"><div class="feed"><div class="title-row"><h1>No reviews for <em>“${esc(q)}”</em></h1><small>${r.took_ms} ms</small></div>
      <div class="box"><div class="k">No review has all of these words</div><p>Every word exists in some review, but none contains <b>all</b> of: ${r.words.map(w => `<b>${esc(w)}</b>`).join(", ")}. Try fewer words.</p></div></div>${sidebar("results")}</div>`;
    wireSidebar(); return;
  }
  view.innerHTML = `<div class="layout"><div class="feed">
    <div class="title-row"><h1>Results for <em>“${esc(q)}”</em></h1><small>${fnum(r.total)} result${r.total === 1 ? "" : "s"} · ${r.took_ms} ms</small></div>
    <div class="strip"><span>Reviews containing every word:</span>${[...new Set(r.words.map(w => w.toLowerCase()))].map(w => `<span class="chip">${esc(w)}</span>`).join("")}
      ${r.semantic_used && r.similar.length ? `<span>+ similar:</span>${r.similar.map(w => `<span class="chip sim">${esc(w)}</span>`).join("")}` : ""}
      <span class="sp"></span>${semBtn}<span class="pill-on">Best match first</span></div>
    <div id="cards" style="display:flex;flex-direction:column;gap:14px"></div><div id="moreWrap" style="display:flex;flex-direction:column"></div>
  </div>${sidebar("results")}</div>`;
  wireSidebar();
  $("#sem").addEventListener("click", () => go(q, !sem));
  const cards = $("#cards"), wrap = $("#moreWrap");
  const addCards = res => { cards.insertAdjacentHTML("beforeend", res.results.map(p => card(p, q)).join("")); shown += res.results.length; };
  const moreBtn = () => {
    wrap.innerHTML = shown < r.total ? `<button class="more" id="more">Show more (${r.total - shown} left)</button>` : "";
    const b = $("#more"); if (b) b.addEventListener("click", async () => { b.disabled = true; b.textContent = "Loading…"; try { addCards(await fetchPage(shown)); } catch {} moreBtn(); });
  };
  addCards(r); moreBtn();
}

/* ---------- full review ---------- */
async function pageReview(id, q) {
  view.innerHTML = `<div class="feed" style="max-width:900px;margin:0 auto"><div class="skel"></div></div>`;
  try {
    const r = await api(`/api/review/${id}` + (q ? `?q=${encodeURIComponent(q)}` : ""));
    view.innerHTML = `<div class="feed" style="max-width:900px;margin:0 auto">
      <button class="back" id="back">${ICON.back}Back</button>
      <article class="post"><div class="rail">${ICON.up}<b>${fnum(r.votes)}</b><span>helpful</span></div>
      <div class="pbody full"><div class="meta"><span class="star ${r.rating <= 2 ? "low" : ""}">★ ${Number(r.rating).toFixed(1)}</span><span>·</span><span>${fdate(r.timestamp)}</span><span>·</span><span>${fnum(r.words)} words</span>${r.added ? '<span class="tag new">added by you</span>' : ""}</div>
      <h1>${esc(r.title)}</h1><div class="text">${segs(r.text)}</div></div></article></div>`;
    $("#back").addEventListener("click", () => history.length > 1 ? history.back() : (location.hash = "#/"));
  } catch (e) {
    view.innerHTML = `<div class="feed" style="max-width:900px;margin:0 auto"><button class="back" onclick="history.back()">${ICON.back}Back</button><div class="box"><p>${esc(e.message)}</p></div></div>`;
  }
}

/* ---------- add a review ---------- */
function pageAdd() {
  let rating = 0;
  view.innerHTML = `<div class="feed" style="max-width:820px;margin:0 auto">
    <div class="title-row"><h1>Add a review</h1><small>It becomes searchable right away</small></div>
    <div class="box form" id="addBox">
      <label for="t">Headline</label><input id="t" type="text" maxlength="160" placeholder="Sum up your review in one line">
      <label>Rating</label><div class="stars" id="stars">${[1, 2, 3, 4, 5].map(n => `<button type="button" data-n="${n}" aria-label="${n} stars">${n}</button>`).join("")}</div>
      <label for="body">Your review</label><textarea id="body" placeholder="What did you like or dislike? Mention the game or product, how it plays and whether it was worth the price."></textarea>
      <div class="formfoot"><button class="btn-red" id="submit">Submit review</button><span class="err" id="err"></span><span class="counter" id="wc">0 words</span></div>
    </div></div>`;
  const body = $("#body");
  body.addEventListener("input", () => { const n = (body.value.match(/[A-Za-z0-9']+/g) || []).length; $("#wc").textContent = n + " word" + (n === 1 ? "" : "s"); });
  $("#stars").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; rating = +b.dataset.n; view.querySelectorAll("#stars button").forEach(x => x.classList.toggle("on", +x.dataset.n <= rating)); });
  $("#submit").addEventListener("click", async () => {
    const btn = $("#submit"), err = $("#err"); err.textContent = ""; btn.disabled = true; btn.textContent = "Adding…";
    try {
      const r = await api("/api/add", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: $("#t").value, rating, text: body.value }) });
      status.num_docs = r.num_docs;
      $("#addBox").innerHTML = `<div class="ok"><h1>Review added</h1><p style="margin:0;color:var(--body);font-size:16px;line-height:1.6">Your review has ${fnum(r.words)} words${r.new_words ? ` and introduced ${r.new_words} new searchable word${r.new_words > 1 ? "s" : ""}` : ""}. It is searchable now.</p>
        <div class="row"><a class="btn-red" style="display:inline-flex;align-items:center;height:44px;padding:0 24px" href="#/review/${r.doc_id}">View my review</a><a class="more" style="margin:0" href="#/add">Add another</a></div></div>`;
    } catch (e) { err.textContent = e.message; btn.disabled = false; btn.textContent = "Submit review"; }
  });
}

/* ---------- autocomplete dropdown ---------- */
let sugg = [], active = -1, ddTimer = 0, ddSeq = 0, navigated = false;
function closeDropdown() { dd.hidden = true; active = -1; }
function paintDropdown(items, took) {
  sugg = items; active = items.length ? 0 : -1;
  if (!items.length) return closeDropdown();
  const typed = input.value.replace(/\s+$/, ""), lastLen = (typed.split(" ").pop() || "").length;
  const fuzzy = items[0].fuzzy;
  dd.innerHTML = `<div class="dd-head">${fuzzy ? "Did you mean" : "Suggestions"}</div>` + items.map((s, i) => {
    const head = s.text.slice(0, s.text.length - s.word.length), w = s.word;
    const label = fuzzy ? `${esc(head)}${esc(w)}` : `${esc(head)}<b>${esc(w.slice(0, lastLen))}</b>${esc(w.slice(lastLen))}`;
    return `<div class="dd-item ${i === 0 ? "on" : ""}" data-i="${i}">${ICON.search(i === 0 ? "#E4E4E7" : "#7A7A80")}<span class="t">${label}</span>${s.count ? `<span class="n">${fnum(s.count)} review${s.count === 1 ? "" : "s"}</span>` : ""}</div>`;
  }).join("") + `<div class="dd-foot">${fuzzy ? "No word starts with what you typed." : "Suggestions finish the last word you type."}${took != null ? ` · ${took} ms` : ""}</div>`;
  dd.hidden = false;
}
input.addEventListener("input", () => {
  navigated = false; clearTimeout(ddTimer);
  const v = input.value;
  if (!v.trim() || /\s$/.test(v)) return closeDropdown();
  ddTimer = setTimeout(async () => {
    const my = ++ddSeq;
    try { const r = await api("/api/suggest?q=" + encodeURIComponent(v)); if (my === ddSeq && document.activeElement === input) paintDropdown(r.items, r.took_ms); } catch {}
  }, 60);
});
function setActive(i) { active = i; dd.querySelectorAll(".dd-item").forEach((el, k) => el.classList.toggle("on", k === i)); }
input.addEventListener("keydown", e => {
  if (dd.hidden || !sugg.length) return;
  if (e.key === "ArrowDown") { e.preventDefault(); navigated = true; setActive((active + 1) % sugg.length); }
  else if (e.key === "ArrowUp") { e.preventDefault(); navigated = true; setActive((active - 1 + sugg.length) % sugg.length); }
  else if (e.key === "Escape") closeDropdown();
  else if (e.key === "Tab" && active >= 0) { e.preventDefault(); input.value = sugg[active].text + " "; closeDropdown(); }
  else if (e.key === "Enter" && navigated && active >= 0) { e.preventDefault(); const t = sugg[active].text; input.value = t; closeDropdown(); go(t); }
});
dd.addEventListener("mousedown", e => {
  const it = e.target.closest(".dd-item"); if (!it) return;
  e.preventDefault(); const s = sugg[+it.dataset.i]; input.value = s.text; closeDropdown(); go(s.text);
});
input.addEventListener("blur", () => setTimeout(closeDropdown, 100));
form.addEventListener("submit", e => { e.preventDefault(); closeDropdown(); go(input.value); });

/* ---------- start ---------- */
window.addEventListener("hashchange", route);
api("/api/status").then(s => { status = s; }).catch(() => {}).finally(route);
})();
