"""
A local stand-in for LinkedIn's post search page, for scrolling tests in a real browser (no LinkedIn involved).
Behaves like the real one where it matters for scrolling:
  · posts are long, and collapsed until their "…more" toggle is clicked (the scraper expands them, so the page
    gets several thousand pixels tall per batch of 10)
  · the next batch of 10 loads only when the bottom of the list comes into view, after a network-like delay
  · mode "window": the page itself scrolls · "inner": only an inner results panel scrolls (window.scrollBy does
    nothing) · "button": after 30 posts, more load only through a "Show more results" button
window.__loaded = posts on the page so far. TOTAL posts exist in all (or `total`).
"""

TOTAL = 60
BATCH = 10

_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Search | LinkedIn</title><style>
  body { margin: 0; font: 15px/1.5 sans-serif; }
  .inner-mode, .inner-mode body { height: 100%; overflow: hidden; }
  #scroller.inner { height: 100vh; overflow-y: auto; }
  #rail { position: fixed; right: 0; top: 0; width: 220px; height: 100vh; overflow-y: auto; background: #eee; }
  #rail div { height: 3000px; }
  main { width: 620px; margin-left: 200px; }
  .card { border: 1px solid #ccc; margin: 10px 0; padding: 10px; }
  .txt.collapsed { max-height: 66px; overflow: hidden; }
  #more { display: none; margin: 20px 200px; }
</style></head><body>
<div id="rail"><div>Add to your feed</div></div>
<div id="scroller" class="__SCROLLER__">
  <main id="list"></main>
  <div id="sentinel" style="height: 4px"></div>
  <button id="more">Show more results</button>
</div>
<script>
const MODE = "__MODE__", TOTAL = __TOTAL__, BATCH = __BATCH__;
window.__loaded = 0;
let busy = false;
function addBatch() {
  const list = document.getElementById("list");
  for (let i = 0; i < BATCH && window.__loaded < TOTAL; i++) {
    const n = ++window.__loaded;
    const lines = Array.from({length: 40}, (_, k) => `Requirement ${k + 1} for role ${n}: Kubernetes, Terraform, AWS.`);
    const card = document.createElement("div");
    card.className = "card";
    card.setAttribute("data-urn", "urn:li:activity:" + (7000000000 + n));
    card.innerHTML = `<a href="https://www.linkedin.com/in/person-${n}/">Recruiter ${n}</a>
      <div class="txt collapsed update-components-text">Hiring DevOps Engineer number ${n}. Mail jobs${n}@example.com
      ${lines.join("<br>")}</div>
      <button class="feed-shared-inline-show-more-text__see-more-less-toggle">…more</button>
      <button aria-label="React Like">Like</button><button>Comment</button>`;
    card.querySelector(".feed-shared-inline-show-more-text__see-more-less-toggle").onclick =
      () => card.querySelector(".txt").classList.remove("collapsed");
    list.appendChild(card);
  }
}
function later() {
  if (busy || window.__loaded >= TOTAL) return;
  if (MODE === "button" && window.__loaded >= 30) { document.getElementById("more").style.display = "block"; return; }
  busy = true;
  setTimeout(() => { addBatch(); busy = false; check(); }, 700);           // network-like delay
}
function check() {                                                       // still at the bottom: keep loading
  const s = document.getElementById("sentinel").getBoundingClientRect();
  if (s.top < innerHeight + 100) later();
}
document.getElementById("more").onclick = () => {
  document.getElementById("more").style.display = "none";
  setTimeout(() => { addBatch(); check(); }, 700);
};
addBatch();
new IntersectionObserver(es => es.forEach(e => e.isIntersecting && later()), {
  root: MODE === "inner" ? document.getElementById("scroller") : null, rootMargin: "100px",
}).observe(document.getElementById("sentinel"));
</script></body></html>"""


def fake_search_page(mode: str = "window", total: int = TOTAL) -> str:
    html = (_PAGE.replace("__MODE__", mode).replace("__TOTAL__", str(total)).replace("__BATCH__", str(BATCH))
            .replace("__SCROLLER__", "inner" if mode == "inner" else ""))
    if mode == "inner":
        html = html.replace("<html>", '<html class="inner-mode">', 1)
    return html
