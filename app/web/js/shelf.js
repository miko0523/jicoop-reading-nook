// 书架：图书馆陈列。在读的封面朝外，其余露书脊；书高按章节数；书签 = 有成员找主人
import { loadAll, store, isOurs, bookStatus, serialTag, ribbonsOf, newChapterDot, lastReadAt } from "./store.js?v=v1";
import { PEOPLE, SITE, person, esc } from "./people.js?v=v1";
import { coverOf, coverSync } from "./covers.js?v=v1";
import { dominantColor } from "./spinecolor.js?v=v1";
import { state as unreadState } from "./unread.js?v=v1";

const COVER_CONCURRENCY = 3;

function ribbonHtml(actors) {
  return actors.map((a, i) => `<span class="ribbon" style="left:${6 + i * 9}px;background:${person(a).color}"></span>`).join("");
}

function spineHtml(book) {
  const status = bookStatus(book);
  const ribbons = ribbonsOf(book.slug);
  const tag = serialTag(book);
  const face = status === "reading"; // 封面朝外本身就表示在读（返修一：不再叠进度线和"在读 · x/y 章"）
  const art = coverSync(book.slug);
  // 封面朝外：有封面图整张垫底；书脊：不放插画，有封面的用封面主色从顶部渐变（tintSpines() 异步上色）
  const img = face ? art.cover : null;
  const cls = ["spine", face ? "face" : "", ribbons.length ? "has-ribbon" : "", img ? "has-img" : ""].filter(Boolean).join(" ");
  const href = `#/book/${encodeURIComponent(book.slug)}`;
  const by = face && book.author ? `<small class="by">${esc(book.author)}</small>` : "";
  // 封面插画单独一个 .art，只占书名/作者下方（fitCoverArt 量高度），不压字
  let inner = ribbonHtml(ribbons) + (img ? `<i class="art" style="background-image:url('${img}')"></i>` : "") + (face
    ? `<span class="body"><span class="title">${esc(book.title)}</span>${by}</span>`
    : `<span class="title">${esc(book.title)}</span>`);
  if (face && tag) inner += `<span class="tag">${tag}</span>`;
  if (newChapterDot(book)) inner += `<span class="newdot" title="有新章"></span>`;
  const title = `${book.title}${book.author ? " · " + book.author + " 著" : ""}${tag ? " · " + tag : ""}`;
  return `<span class="slot"><a class="${cls}" style="--n:${book.chapters.length}" href="${href}" title="${esc(title)}" data-slug="${esc(book.slug)}">${inner}</a></span>`;
}

function groupHtml(name, books) {
  const body = books.length
    ? `<div class="shelf">${books.map(spineHtml).join("")}</div>`
    : `<div class="shelf empty">这一格还空着</div>`;
  return `<section class="group"><div class="shelf-name"><span class="label">${name}</span><span class="label">${books.length}</span></div><div class="case">${body}</div></section>`;
}

function legendHtml() {
  // 成员按配置顺序在前、主人在后；顺序直接取 PEOPLE 的键（applyMembers 先放成员再放主人）
  const keys = [...Object.keys(PEOPLE).filter((k) => k !== "user"), "user"];
  const items = keys.map((k) => `<span><i style="background:${PEOPLE[k].color}"></i>${esc(PEOPLE[k].name)}</span>`).join("");
  return `<div class="legend"><span>书签 = 有人找你：</span>${items}</div>`;
}

/** 书脊竖排书名（定稿）：① 默认字号放不下就每次缩 0.5px，下限 手机 10px / 桌面 11px；
 *  ② 到下限仍放不下 → 竖排两列（在书脊宽度内居中）；③ 两列还放不下、或书脊太窄排不下两列 → 给这本书一个"最矮高度"，书名必须完整 */
function fitTitles(root) {
  const min = window.matchMedia("(min-width: 900px)").matches ? 11 : 10;
  root.querySelectorAll(".spine:not(.face)").forEach((sp) => {
    const t = sp.querySelector(".title"); if (!t) return;
    t.classList.remove("two-col"); t.style.cssText = ""; sp.style.height = "";
    const padTop = parseFloat(getComputedStyle(sp).paddingTop);
    const avail = () => sp.clientHeight - padTop - 6;
    let size = parseFloat(getComputedStyle(t).fontSize);
    while (t.scrollHeight > avail() && size > min) { size = Math.max(min, size - 0.5); t.style.fontSize = `${size}px`; }
    if (t.scrollHeight <= avail()) return;
    // 两列：限高让它折行（vertical-rl 下折行 = 往左开新列），列数不能超过 2、总宽不能超书脊
    t.classList.add("two-col"); t.style.maxHeight = `${avail()}px`;
    const fitsTwo = () => t.getBoundingClientRect().width <= sp.clientWidth - 2 && t.scrollHeight <= avail() + 1;
    if (fitsTwo()) return;
    // 最矮高度兜底：两列放得下宽度就按两列算，否则单列
    const advance = size * 1.3; // 字号 + letter-spacing .15em + 余量
    const twoColWide = size * 1.35 * 2 + 2 <= sp.clientWidth - 2;
    if (!twoColWide) { t.classList.remove("two-col"); t.style.maxHeight = ""; }
    const cols = twoColWide ? 2 : 1;
    const needed = Math.ceil(Math.ceil(t.textContent.length / cols) * advance) + padTop + 8;
    const cap = parseFloat(getComputedStyle(sp.closest(".shelf")).getPropertyValue("--shelf-h")) || needed;
    sp.style.height = `${Math.min(cap, Math.max(sp.clientHeight, needed))}px`;
    if (twoColWide) t.style.maxHeight = `${avail()}px`;
  });
}
/** 封面朝外的书名：字多先逐级缩字号（下限 手机 14px / 桌面 16px），缩到下限仍放不下一行才换行（换行仍走 CSS text-wrap: balance） */
function fitFaceTitles(root) {
  const min = window.matchMedia("(min-width: 900px)").matches ? 16 : 14;
  root.querySelectorAll(".spine.face .title").forEach((t) => {
    t.style.cssText = "white-space:nowrap";
    let size = parseFloat(getComputedStyle(t).fontSize);
    const width = () => t.parentElement.clientWidth;
    while (t.scrollWidth > width() && size > min) { size = Math.max(min, size - 0.5); t.style.fontSize = `${size}px`; }
    if (t.scrollWidth > width()) t.style.whiteSpace = ""; // 到下限还放不下：换行
    // 换行后单个长词（Moominland）仍比封面宽：继续缩到 11px，别顶到书边（10/1 主人）
    while (t.scrollWidth > width() && size > 11) { size = Math.max(11, size - 0.5); t.style.fontSize = `${size}px`; }
  });
}

/** 封面分两区锁死（10/1 主人："锁一下书名的区域和图的区域"）：书名/作者区固定占封面上 45%，放不下就缩字（下限 10px）；
 *  图区固定是剩下那块，书名换不换行都一样高——之前图区跟着书名走，书名一换行图区变矮、图被裁。插画不得压书名/作者（9/28）。 */
const TITLE_ZONE = 0.45;
function fitCoverArt(root) {
  root.querySelectorAll(".spine.face").forEach((sp) => {
    const body = sp.querySelector(".body"); if (!body) return;
    body.style.height = "";
    const top = body.getBoundingClientRect().top - sp.getBoundingClientRect().top;
    const zone = Math.round(sp.clientHeight * TITLE_ZONE - top);
    const t = body.querySelector(".title");
    let size = t ? parseFloat(getComputedStyle(t).fontSize) : 0;
    while (t && body.scrollHeight > zone && size > 10) { size = Math.max(10, size - 0.5); t.style.fontSize = `${size}px`; }
    body.style.height = `${zone}px`;
    const art = sp.querySelector(".art"); if (!art) return;
    const avail = Math.floor(sp.getBoundingClientRect().bottom - body.getBoundingClientRect().bottom) - 10;
    if (avail >= 28) { art.style.height = `${avail}px`; art.style.display = ""; } else art.style.display = "none";
  });
}
let resizeTimer = 0;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { fitTitles(document); fitFaceTitles(document); fitCoverArt(document); }, 150); });

/** 书脊上色：有封面图的书取封面主色，从顶部往下渐变到书高 50% 消失；没封面的保持纸色 */
function tintSpines(root) {
  root.querySelectorAll(".spine:not(.face)[data-slug]").forEach((sp) => {
    const { cover, image } = coverSync(sp.dataset.slug);
    if (!cover) return;
    dominantColor(cover, null, image).then((c) => { if (c) { sp.style.setProperty("--tint", c); sp.classList.add("tinted"); } });
  });
}

/** 封面逐张补：书架先按"没图"渲染，每本各自探测，回来一本更新一本。
 *  已探测过有图的（二次进书架）spineHtml/tintSpines 已处理，这里跳过。 */
function fillCovers(root, isCurrent = () => true) {
  const spines = [...root.querySelectorAll(".spine[data-slug]")]
    .sort((a, b) => Number(b.classList.contains("face")) - Number(a.classList.contains("face")));
  const attached = (sp) => isCurrent() && sp.isConnected && root.contains(sp);
  let index = 0;
  async function fillNext() {
    while (index < spines.length && isCurrent()) {
      const sp = spines[index++];
      const slug = sp.dataset.slug;
      if (!attached(sp) || coverSync(slug).cover) continue;
      const art = await coverOf(slug).catch(() => null);
      if (!art?.cover || !attached(sp)) continue;
      if (sp.classList.contains("face")) {
        if (sp.querySelector(".art")) continue;
        const el = document.createElement("i");
        el.className = "art";
        el.style.backgroundImage = `url('${art.cover}')`;
        const body = sp.querySelector(".body");
        if (body) sp.insertBefore(el, body); // ribbon 之后、.body 之前
        else sp.appendChild(el);
        sp.classList.add("has-img");
        fitCoverArt(sp.parentElement); // 只重排这一本（.slot 内）
      } else {
        dominantColor(art.cover, null, art.image).then((c) => {
          if (c && attached(sp)) { sp.style.setProperty("--tint", c); sp.classList.add("tinted"); }
        });
      }
    }
  }
  for (let i = 0; i < Math.min(spines.length, COVER_CONCURRENCY); i++) void fillNext();
}

export async function renderShelf(root, isCurrent = () => true) {
  root.innerHTML = `<div class="loading label">整理书架中…</div>`;
  await loadAll(true);
  if (!isCurrent()) return;
  const ours = store.books.filter(isOurs);
  const imported = store.books.filter((b) => !isOurs(b));
  const order = { reading: 0, unread: 1, finished: 2 };
  // 在读的都封面朝外、按最近一次读的时间排（越近越靠前）；其余按更新时间
  const sortBooks = (arr) => arr.sort((a, b) => order[bookStatus(a)] - order[bookStatus(b)]
    || lastReadAt(b) - lastReadAt(a)
    || String(b.updated || b.created || "").localeCompare(String(a.updated || a.created || "")));
  sortBooks(ours); sortBooks(imported);
  const serial = ours.filter((b) => serialTag(b) === "连载").length;
  const unread = store.books.reduce((n, b) => n + (unreadState.books[b.slug]?.count || 0), 0);
  const unreadLabel = unreadState.source === "api" ? `你有 <b>${unread}</b> 条待看` : "待看汇总暂不可用";
  root.innerHTML = `
    <div class="shelf-page">
      <div class="page-head">
        <div><div class="label">${esc(SITE.name)}</div><h1>书架</h1>
          <div class="sub">${serial} 本在连载　·　${unreadLabel}</div></div>
        <div class="legend-desk">${legendHtml()}</div>
      </div>
      ${groupHtml("我们写的", ours)}
      ${groupHtml("导入的书", imported)}
      <div class="shelf-foot"><div class="legend-mobile">${legendHtml()}</div>${store.books.length ? "" : `<span class="label">书架还空着，去旧版页面传一本 txt</span>`}</div>
    </div>`;
  tintSpines(root);
  const fitAll = () => { fitTitles(root); fitFaceTitles(root); fitCoverArt(root); }; // 缩完书名再量插画区
  fitAll();
  fillCovers(root, isCurrent);
  if (document.fonts?.ready) document.fonts.ready.then(() => { if (isCurrent()) fitAll(); });
}
