// 书架（视觉第二版「封面墙」）：顶部「最近在读」续读卡 + 每本一张 2:3 立体封面。
// 数据口径与旧书架一致：分「我们写的 / 导入的书」，在读的按最近一次读的时间排前、其余按更新时间；
// 书签 = 有成员找主人（ribbonsOf），新章 = 本机记的章数比现在少（newChapterDot），连载/完结标签 = serialTag。
// 封面图仍是逐本探测（并发 3，书数据先画、封面后补）。先画成什么版式看本机记录（covers.js）：记过有图直接画封面、
// 记过没图直接画布面，整个过程不切版式；第一次见到的书先画布面，探到图再把封面层叠在布面上淡入（约 200ms），
// 淡入完才摘掉底下的布面层——只允许「布面 → 封面」这一种变化，不会出现「封面版式 → 布面」的突变。
import { loadAll, store, isOurs, bookStatus, serialTag, ribbonsOf, newChapterDot, lastReadAt, progressOf, resumeOf } from "./store.js?v=v1";
import { PEOPLE, person, esc } from "./people.js?v=v1";
import { coverOf, coverSync, coverProbed } from "./covers.js?v=v1";
import { state as unreadState } from "./unread.js?v=v1";

const COVER_CONCURRENCY = 3;
// 无封面书一律用素布面（theme.css 的 .linen-plain）：成员是可配置的，不按作者写死配色
function linenOf() {
  return "linen-plain";
}

function legendHtml() {
  // 成员按配置顺序在前、主人在后；顺序直接取 PEOPLE 的键（applyMembers 先放成员再放主人）
  const keys = [...Object.keys(PEOPLE).filter((k) => k !== "user"), "user"];
  const items = keys.map((k) => `<span><i style="background:${PEOPLE[k].color}"></i>${esc(PEOPLE[k].name)}</span>`).join("");
  return `<div class="legend"><span>书签 = 有人找你：</span>${items}</div>`;
}

function ribbonsHtml(actors) {
  if (!actors.length) return "";
  return `<div class="ribbons">${actors.map((a) => `<i class="ribbon" style="background:${person(a).color}"></i>`).join("")}</div>`;
}

/** 封面层：有图版式（书名作者在上、插画在下）。extra 是附加类名（淡入层用） */
function imgLayerHtml(book, art, extra = "") {
  const tag = serialTag(book);
  return `<div class="cover-inner paper-grain is-img${extra}">${tag ? `<span class="cover-tag">${tag}</span>` : ""}`
    + `<div class="cover-top"><div class="cover-title">${esc(book.title)}</div>${book.author ? `<div class="cover-author">${esc(book.author)}</div>` : ""}</div>`
    + `<div class="cover-art" style="background-image:url('${art.cover}')"></div></div>`;
}

/** 布面层：书名作者烫在布面上（无外框） */
function linenLayerHtml(book) {
  const tag = serialTag(book);
  return `<div class="cover-inner paper-grain is-linen">${tag ? `<span class="cover-tag">${tag}</span>` : ""}`
    + `<div class="foil-block"><span class="foil-rule"></span><div class="foil-title">${esc(book.title)}</div>${book.author ? `<div class="foil-author">${esc(book.author)}</div>` : ""}</div>`
    + `<div class="foil-foot">${book.chapters.length} 章</div></div>`;
}

/** 一本书的封面块：有图（记录或本次探测）画封面，否则画布面——没探测过、没记录的书也先画布面 */
function coverHtml(book, art) {
  const cls = art.cover ? "cover" : `cover no-img ${linenOf(book)}`;
  return `<div class="${cls}" data-cover="${esc(book.slug)}">${ribbonsHtml(ribbonsOf(book.slug))}${art.cover ? imgLayerHtml(book, art) : linenLayerHtml(book)}</div>`;
}

/** 封面下只留一行：读到几章（电脑「读到 12/18 章」、手机「12/18章」）+ 新章胶囊；不重复书名 */
function footHtml(book) {
  const p = progressOf(book);
  let text;
  if (bookStatus(book) === "finished") text = `读完了<span class="lg"> · 共 ${p.total} 章</span>`;
  else if (p.started) text = `<span class="lg">读到 </span>${p.ch + 1}/${p.total}<span class="lg"> </span>章`;
  else text = `共 ${p.total} 章`;
  return `<div class="book-foot"><span class="prog">${text}</span>${newChapterDot(book) ? `<span class="badge-new">新章</span>` : ""}</div>`;
}

function bookHtml(book) {
  const tag = serialTag(book);
  const title = `${book.title}${book.author ? " · " + book.author + " 著" : ""}${tag ? " · " + tag : ""}`;
  return `<a class="book" href="#/book/${encodeURIComponent(book.slug)}" title="${esc(title)}" aria-label="${esc(title)}" data-slug="${esc(book.slug)}">`
    + `${coverHtml(book, coverSync(book.slug))}${footHtml(book)}</a>`;
}

function groupHtml(name, books) {
  const body = books.length
    ? `<div class="shelf-grid">${books.map(bookHtml).join("")}</div>`
    : `<div class="shelf-empty">这一格还空着</div>`;
  return `<section class="shelf-sec"><div class="sec-bar"><span class="sec-title">${name}</span><span class="sec-count">${books.length} 本</span></div>${body}</section>`;
}

/* ---------- 最近在读 ----------
 * 后端没有单独的「最近阅读」接口，用书架已经拿到的两样：阅读状态是「在读」（library=reading 或有进度记录），
 * 且有进度记录或最近打开时间；按 lastReadAt（进度 ts，没有就本机最近打开时间）排，最近的在前。
 * 一本都没有就不显示续读卡。点续读卡直接进阅读页，落在「上次停的那一章」（resumeOf，同书详情「继续读」）。 */
export function readingNow(books = store.books) {
  return books
    .filter((b) => bookStatus(b) === "reading" && (store.progress[b.slug] || lastReadAt(b) > 0))
    .sort((a, b) => lastReadAt(b) - lastReadAt(a));
}

function resumeTarget(book) {
  const p = progressOf(book);
  const r = resumeOf(book);
  return { ch: r !== null ? r : (p.started ? p.ch : 0), p };
}

function thumbHtml(book, art) {
  const cls = art.cover ? "now-thumb has-img" : `now-thumb no-img ${linenOf(book)}`;
  return `<div class="${cls}" data-thumb="${esc(book.slug)}">${art.cover ? `<div class="art" style="background-image:url('${art.cover}')"></div>` : ""}</div>`;
}

function nowCardHtml(book) {
  const { ch, p } = resumeTarget(book);
  const pct = p.started ? Math.round(p.ratio * 100) : 0;
  const who = book.author ? `${esc(book.author)} 著` : "导入的书";
  const where = p.started ? `读到第 ${p.ch + 1} / ${p.total} 章` : `共 ${p.total} 章`;
  return `<a class="now-card paper-grain" href="#/read/${encodeURIComponent(book.slug)}/${ch}" data-resume="${esc(book.slug)}" data-ch="${ch}">
    ${thumbHtml(book, coverSync(book.slug))}
    <div class="now-info">
      <div class="now-top-line"><span class="now-title">${esc(book.title)}</span>${newChapterDot(book) ? `<span class="badge-new">新章</span>` : ""}</div>
      <div class="now-meta">${who}　·　${where}</div>
      <div class="now-prog"><i style="width:${pct}%"></i></div>
    </div>
    <span class="now-go">继续读 →</span></a>`;
}

function mobileResumeHtml(book) {
  const { ch, p } = resumeTarget(book);
  const chip = newChapterDot(book) ? "新章" : "在读";
  return `<a class="mobile-resume paper-grain" href="#/read/${encodeURIComponent(book.slug)}/${ch}" data-resume="${esc(book.slug)}" data-ch="${ch}">
    <span class="mr-left"><span class="badge-new">${chip}</span><span class="mr-t">${esc(book.title)}</span>`
    + `${p.started ? `<span class="mr-ch">第 ${p.ch + 1}/${p.total} 章</span>` : ""}</span><span class="mr-go">续读 →</span></a>`;
}

function resumeHtml(reading) {
  if (!reading.length) return "";
  return `<div class="desk-now">${reading.slice(0, 2).map(nowCardHtml).join("")}</div>${mobileResumeHtml(reading[0])}`;
}

/** 淡入：把新的一层叠在 el 里原有内容之上，透明度 0→1（约 200ms，prefers-reduced-motion 时直接换），
 *  淡入完再摘掉底下的旧层、把 el 的类名换成 finalClass。旧层和新层同时在场时文字只是交叉淡化，不会跳位。 */
function fadeInLayer(el, layerHtml, finalClass) {
  const under = [...el.children].filter((c) => !c.classList.contains("ribbons"));
  el.insertAdjacentHTML("beforeend", layerHtml);
  const layer = el.lastElementChild;
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    under.forEach((c) => c.remove());
    layer.classList.remove("fade-layer", "fade-in");
    el.className = finalClass;
  };
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) { finish(); return; }
  layer.addEventListener("transitionend", finish, { once: true });
  setTimeout(finish, 450); // 兜底：标签页在后台时 transitionend 可能不来
  requestAnimationFrame(() => requestAnimationFrame(() => layer.classList.add("fade-in")));
}

/** 封面逐本补：本次还没探测过的书逐本探（并发 3），结果回写本机记录（covers.js）。
 *  画面上只做一种变化：当前是布面、探到有图 → 封面层淡入盖上来（续读卡缩略图同理）。
 *  当前已是封面而这次没探到（图被撤了 / 网络错误）→ 这次不动，记录已更新，下次进来按新记录画。 */
function fillCovers(root, books, isCurrent = () => true) {
  const bySlug = new Map(books.map((b) => [b.slug, b]));
  const slots = [...root.querySelectorAll("[data-cover], [data-thumb]")];
  const slugs = [...new Set(slots.map((el) => el.dataset.cover || el.dataset.thumb))]
    .filter((slug) => bySlug.has(slug) && !coverProbed(slug));
  const attached = (el) => isCurrent() && el.isConnected && root.contains(el);
  let index = 0;
  async function fillNext() {
    while (index < slugs.length && isCurrent()) {
      const slug = slugs[index++];
      const art = await coverOf(slug).catch(() => null);
      if (!art || !art.cover || !isCurrent()) continue;
      const book = bySlug.get(slug);
      for (const el of slots) {
        if (!attached(el) || !el.classList.contains("no-img")) continue;
        if (el.dataset.cover === slug) fadeInLayer(el, imgLayerHtml(book, art, " fade-layer"), "cover");
        else if (el.dataset.thumb === slug) fadeInLayer(el, `<div class="art fade-layer" style="background-image:url('${art.cover}')"></div>`, "now-thumb has-img");
      }
    }
  }
  for (let i = 0; i < Math.min(slugs.length, COVER_CONCURRENCY); i++) void fillNext();
}

export async function renderShelf(root, isCurrent = () => true) {
  root.innerHTML = `<div class="loading label">整理书架中…</div>`;
  await loadAll(true);
  if (!isCurrent()) return;
  const ours = store.books.filter(isOurs);
  const imported = store.books.filter((b) => !isOurs(b));
  const order = { reading: 0, unread: 1, finished: 2 };
  // 在读的排前、按最近一次读的时间排（越近越靠前）；其余按更新时间
  const sortBooks = (arr) => arr.sort((a, b) => order[bookStatus(a)] - order[bookStatus(b)]
    || lastReadAt(b) - lastReadAt(a)
    || String(b.updated || b.created || "").localeCompare(String(a.updated || a.created || "")));
  sortBooks(ours); sortBooks(imported);
  const serial = ours.filter((b) => serialTag(b) === "连载").length;
  const unread = store.books.reduce((n, b) => n + (unreadState.books[b.slug]?.count || 0), 0);
  const unreadLabel = unreadState.source === "api" ? `你有 <b>${unread}</b> 条待看` : "待看汇总暂不可用";
  root.innerHTML = `
    <div class="page-wide shelf-page">
      <div class="page-head">
        <div><h1>书架</h1><div class="sub">${serial} 本在连载　·　${unreadLabel}</div></div>
        ${legendHtml()}
      </div>
      ${resumeHtml(readingNow())}
      ${groupHtml("我们写的", ours)}
      ${groupHtml("导入的书", imported)}
      ${store.books.length ? "" : `<div class="shelf-foot">书架还空着，去<a href="#/upload">添书</a>传一本 txt。</div>`}
    </div>`;
  fillCovers(root, store.books, isCurrent);
}
