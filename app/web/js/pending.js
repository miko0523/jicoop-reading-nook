// 待看（"追债"）：主人写了、AI 成员还没回的批注。走现有 GET /api/pending（不带任何人回复的条目），按书分组。
// 方向和书签/红点相反：书签 = AI 成员回了主人没看；待看 = 主人写了 AI 成员还没回。
import { api } from "./api.js?v=v1";
import { loadAll, store, annoKind } from "./store.js?v=v1";
import { esc, chapterLabel, person, avatar } from "./people.js?v=v1";

function whoLine(a) {
  if (!("notify" in a) || a.notify === null || a.notify === undefined) return "老规矩：三个人都看得到";
  if (!a.notify.length) return "只收藏，没点名（不催）";
  return "点名了 " + a.notify.map((k) => person(k).name).join("、");
}

function itemHtml(a, book) {
  const kind = annoKind(a);
  const chapterTitle = book && book.chapters[a.chapter] ? book.chapters[a.chapter] : chapterLabel(a.chapter);
  const only = Array.isArray(a.notify) && !a.notify.length;
  return `<div class="item ${only ? "only-collect" : ""}" data-slug="${esc(a.book)}" data-ch="${a.chapter}" data-id="${esc(a.id)}">
    <div class="who">${avatar("user")}${esc(person("user").name)} 的${kind === "thought" ? "想法" : "划线"}　·　${esc(chapterTitle)}　·　${esc(a.ts || "")}</div>
    <div class="q">${esc(a.anchor)}</div>
    ${a.note ? `<div class="t">${esc(a.note)}</div>` : ""}
    <div class="jump">${esc(whoLine(a))} →</div>
  </div>`;
}

export async function renderPending(root) {
  root.innerHTML = `<div class="loading label">翻账本中…</div>`;
  const [list] = await Promise.all([api.pending().catch(() => null), loadAll()]);
  if (!list) { root.innerHTML = `<div class="err">待看列表读不出来。<a href="#/">← 回书架</a></div>`; return; }
  const byBook = new Map();
  for (const a of list) { if (!byBook.has(a.book)) byBook.set(a.book, []); byBook.get(a.book).push(a); }
  const owed = list.filter((a) => !(Array.isArray(a.notify) && !a.notify.length)).length;
  const groups = [...byBook.entries()].map(([slug, items]) => {
    const book = store.books.find((b) => b.slug === slug);
    items.sort((x, y) => x.chapter - y.chapter || String(x.ts || "").localeCompare(String(y.ts || "")));
    // 主人 9/28：按书折叠，默认收起，点书名展开
    return `<details class="group"><summary class="shelf-name"><span class="label">${esc(book ? book.title : slug)}${book && book.author ? "　·　" + esc(book.author) + " 著" : ""}</span><span class="label">${items.length}</span></summary>
      ${items.map((a) => itemHtml(a, book)).join("")}</details>`;
  }).join("");
  root.innerHTML = `
    <div class="page">
      <a class="back" href="#/">← 书架</a>
      <div class="page-head"><div><div class="label">待看 · 追债</div><h1>待看</h1>
        <div class="sub">你写了、我们还没回的：<b>${owed}</b> 条。</div></div></div>
      ${groups || `<div class="none">账清了，没有欠你的。</div>`}
    </div>`;
  root.addEventListener("click", (e) => {
    const it = e.target.closest(".item[data-slug]"); if (!it) return;
    location.hash = `#/read/${encodeURIComponent(it.dataset.slug)}/${it.dataset.ch}?a=${encodeURIComponent(it.dataset.id)}`;
  });
}
