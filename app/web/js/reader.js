// 阅读页：正文排版（系统衬线字体栈）、选中划线/写想法、进度记忆、划线/想法面板（底部 tab / 桌面右栏）
import { api } from "./api.js?v=v2";
import { chapterDateLabel, findBook, loadBookAnnotations, store, reloadChapterAnnos, bookStatus, bookUnread, annoKind, serialTag, isOurs, seenChapters } from "./store.js?v=v2";
import { esc, chapterLabel, stripChapterNo, PEOPLE, authorActor, toast, legendHtml } from "./people.js?v=v2";
import { mountPanel } from "./panel.js?v=v2";
import { openCompose } from "./compose.js?v=v2";
import { openSheet, closeSheet, sheetOpen } from "./sheet.js?v=v2";
import { openSettings, getSettings } from "./settings.js?v=v2";
import { markOpened } from "./unread.js?v=v2";
import { loadChapterMedia, mountChapterMedia, openLightbox } from "./chapter-media.js?v=v2";
import { placeFigures, figuresHtml } from "./read-figures.js?v=v2";
import { placeAnnos, resolveParaMarks } from "./anno-locate.js?v=v2";
import { createProgressGate, readHash } from "./paper-paginate.js?v=v2";
import { mountPaperReader } from "./paper-reader.js?v=v2";

export { placeAnnos };

const PAGE_CHARS = 1100; // 与旧阅读器同一分页口径，进度 page 才能两边通用
// 正文插图清单最多等这么久再排正文（清单与正文是并行取的，平常早就到了）；
// 超时就先出正文、这次不放插图，免得一个卡住的静态请求把整章挡住。横幅、语音不受影响照常后挂。
const FIG_WAIT_MS = 1500;
let ctx = null; // 当前阅读上下文（切页时整体丢弃）

/** p 在 ms 内落定就给它的值，否则给 null（不取消 p） */
function within(p, ms) {
  let timer = 0;
  return Promise.race([p, new Promise((resolve) => { timer = setTimeout(() => resolve(null), ms); })])
    .finally(() => clearTimeout(timer));
}

// 半截荧光笔的颜色（按划线的人）：hex → 带透明度 rgba
function tint(hex, alpha) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex));
  if (!m) return hex;
  return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${alpha})`;
}

// 句尾小圆点的底色：一个人=纯色；多人=按人平分的 conic-gradient
function dotBg(actors) {
  const cols = actors.map((k) => (PEOPLE[k] || PEOPLE.user).color);
  if (cols.length <= 1) return cols[0] || PEOPLE.user.color;
  const step = 100 / cols.length;
  return `conic-gradient(${cols.map((c, i) => `${c} ${i * step}% ${(i + 1) * step}%`).join(",")})`;
}

function paginateCount(paras) {
  let pages = 0, n = 0;
  for (const p of paras) { n += p.length; if (n >= PAGE_CHARS) { pages++; n = 0; } }
  return Math.max(1, pages + (n ? 1 : 0));
}

// 共用 anno-locate.js 坐标解析器：默认阅读页与纸书阅读页语义唯一一致
function deco(para, annos, pi) {
  const marks = resolveParaMarks(para, annos, pi);
  if (!marks.length) return esc(para);
  let out = "", pos = 0;
  for (const m of marks) {
    if (m.start > pos) out += esc(para.slice(pos, m.start));
    out += `<mark class="hl" data-id="${esc(m.id)}" style="--hl:${tint(m.color, .32)};--hl-flash:${tint(m.color, .5)}">${esc(para.slice(m.start, m.end))}</mark>`;
    if (m.writers.length) out += `<i class="hl-dot" data-id="${esc(m.id)}" style="background:${dotBg(m.writers)}"></i>`;
    pos = m.end;
  }
  return out + esc(para.slice(pos));
}

// 正文插图跟在第 after_p 段后面（ctx.figs[0] = 章首），只插 <figure>，<p data-pi> 序号照旧
function textHtml() {
  const annos = placeAnnos(store.annos[ctx.slug]?.[ctx.ch]?.annos || [], ctx.paras);
  const figs = ctx.figs;
  if (!ctx.paras.length) return `${figuresHtml(figs[0])}<p class="empty">（本章为空）</p>`;
  return figuresHtml(figs[0]) + ctx.paras.map((p, i) => `<p data-pi="${i}">${deco(p, annos, i)}</p>${figuresHtml(figs[i + 1])}`).join("");
}

function tocHtml(book, cur) {
  return `<ul class="toc">${book.chapters.map((t, i) => `<li class="${i === cur ? "cur" : ""}" data-ch="${i}"><span><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(stripChapterNo(t))}${chapterDateLabel(book, i) ? `<span class="d">${esc(chapterDateLabel(book, i))}</span>` : ""}</span></li>`).join("")}</ul>`;
}

function tabbarHtml() {
  const n = (k) => (store.annos[ctx.slug]?.[ctx.ch]?.annos || []).filter((a) => annoKind(a) === k).length;
  const has = (k) => bookUnread(ctx.slug, k).length > 0;
  return `<button type="button" data-open="shelf">书架</button>
    <button type="button" data-open="toc">目录</button>
    <button type="button" data-open="highlight" class="${has("highlight") ? "has" : ""}">划线 ${n("highlight")}</button>
    <button type="button" data-open="thought" class="${has("thought") ? "has" : ""}">想法 ${n("thought")}</button>`;
}

function refreshAfterChange() {
  if (!ctx) return;
  if (ctx.paper) { ctx.paper.refreshAnnotations(); return; }
  const read = ctx.root.querySelector(".read");
  if (read) read.innerHTML = textHtml();
  const tb = ctx.root.querySelector(".tabbar");
  if (tb) tb.innerHTML = tabbarHtml();
  if (ctx.panel) ctx.panel.render();
  const stat = ctx.root.querySelector(".stat");
  if (stat) stat.innerHTML = statHtml();
}

function statHtml() {
  const annos = store.annos[ctx.slug]?.[ctx.ch]?.annos || [];
  const h = annos.filter((a) => annoKind(a) === "highlight").length;
  return `划线 ${h}　·　想法 ${annos.length - h}<br>${ctx.book.updated ? `更新 ${esc(ctx.book.updated)}<br>` : ""}<span id="pct">读到 ${Math.round(ctx.maxRatio * 100)}%</span>`;
}

function goChapter(ch, id, opts = {}) {
  const qs = [];
  if (id) qs.push(`a=${encodeURIComponent(id)}`);
  if (opts && opts.end) qs.push("end=1");
  location.hash = `#/read/${encodeURIComponent(ctx.slug)}/${ch}${qs.length ? `?${qs.join("&")}` : ""}`;
}

function flashMark(id) {
  if (!ctx) return false;
  if (ctx.paper) return ctx.paper.jumpToAnno(ctx.ch, id);
  const m = ctx.root.querySelector(`mark[data-id="${CSS.escape(id)}"]`);
  if (!m) return false;
  m.scrollIntoView({ block: "center", behavior: "smooth" });
  m.classList.add("flash");
  setTimeout(() => m.classList.remove("flash"), 1600);
  return true;
}

function onJump(ch, id) {
  if (ctx && ctx.paper) {
    if (sheetOpen()) closeSheet();
    ctx.paper.jumpToAnno(ch, id);
    return;
  }
  if (ch === ctx.ch) { if (sheetOpen()) closeSheet(); flashMark(id); } else goChapter(ch, id);
}

function openPanelSheet(tab) {
  const el = openSheet(`<button class="close" data-close aria-label="关闭">×</button><div id="psheet" style="margin-top:6px"></div>`,
    { onClose: () => {
      if (!ctx) return;
      ctx.panel = null;
      const tb = ctx.root.querySelector(".tabbar");
      if (tb) tb.innerHTML = tabbarHtml();
      if (ctx.paper) ctx.paper.refreshAnnotations();
    } });
  const onSeen = () => {
    if (!ctx) return;
    const tb = ctx.root.querySelector(".tabbar");
    if (tb) tb.innerHTML = tabbarHtml();
    if (ctx.paper) ctx.paper.refreshAnnotations();
  };
  ctx.panel = mountPanel(el.querySelector("#psheet"), { slug: ctx.slug, curCh: ctx.ch, tab, onJump, onSeen });
}

function openTocSheet() {
  const el = openSheet(`<button class="close" data-close aria-label="关闭">×</button><div class="label">目录</div>${tocHtml(ctx.book, ctx.ch)}`);
  el.addEventListener("click", (e) => { const li = e.target.closest("li[data-ch]"); if (li) { closeSheet(); goChapter(Number(li.dataset.ch)); } });
}

/* ---------- 选中文字 → 浮条 ---------- */
function selectionInfo() {
  const s = window.getSelection();
  if (!s || s.isCollapsed || !s.rangeCount) return null;
  const text = s.toString().trim();
  if (!text || text.length < 2 || text.length > 300) return null;
  const read = ctx.root.querySelector(".read");
  if (!read.contains(s.anchorNode) || !read.contains(s.focusNode)) return null;
  const range = s.getRangeAt(0);
  const node = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
  const pEl = node && node.closest ? node.closest("p[data-pi]") : null;
  let p = null, o = null;
  if (pEl) {
    p = Number(pEl.dataset.pi);
    const r = document.createRange(); r.selectNodeContents(pEl); r.setEnd(range.startContainer, range.startOffset);
    const off = r.toString().length;
    const pText = ctx.paras[p] || "";
    let cnt = 0, pos = 0;
    for (;;) { const j = pText.indexOf(text, pos); if (j < 0 || j >= off) break; cnt++; pos = j + text.length; }
    o = cnt;
  }
  return { text, p, o, rect: range.getBoundingClientRect() };
}

function showPop() {
  const info = selectionInfo();
  const pop = ctx.root.querySelector(".pop");
  if (!info) { pop.hidden = true; return; }
  ctx.pending = info;
  pop.hidden = false;
  pop.style.setProperty("--pop-top", `${Math.max(60, info.rect.top - 44)}px`);
  pop.style.setProperty("--pop-left", `${Math.max(16, info.rect.left)}px`);
}

function compose(kind) {
  const { slug, ch } = ctx;
  const current = ctx;
  const pend = ctx.pending;
  ctx.root.querySelector(".pop").hidden = true;
  if (!pend) return;
  window.getSelection().removeAllRanges();
  openCompose({
    slug: ctx.slug, ch: ctx.ch, anchor: pend.text, p: pend.p, o: pend.o, kind,
    book: { authorActor: authorActor(ctx.book) },
    onSaved: async () => { await reloadChapterAnnos(slug, ch); if (ctx === current) refreshAfterChange(); },
  });
}

/* ---------- 进度（只往前记） ---------- */
/** (ch, page) 是否比已存进度更靠后；没存过算靠后。导出给测试页用。 */
export function isAhead(saved, ch, page) {
  if (!saved || !Number.isFinite(Number(saved.ch))) return true;
  const sc = Number(saved.ch), sp = Number(saved.page) || 0;
  return ch > sc || (ch === sc && page > sp);
}

function persistProgress(page, ratio) {
  if (!ctx) return;
  if (ratio > ctx.maxRatio) ctx.maxRatio = ratio;
  const shown = Math.round(ctx.maxRatio * 100);
  const pct = ctx.root.querySelector("#pct"); if (pct) pct.textContent = `读到 ${shown}%`;
  const foot = ctx.root.querySelector(".read-foot .pct"); if (foot) foot.textContent = `${shown}%`;
  // 位置一变就存（resume 跟着最后停的地方走）；「读到最远」由后端只往前记，
  // 本地副本按同一口径（章节＋页码，isAhead）更新，书架不用等刷新
  const cur = store.progress[ctx.slug] || {};
  const gate = ctx.progGate;
  if (gate ? gate.claim(ctx.slug, ctx.ch, page, cur) : (cur.ch !== ctx.ch || cur.page !== page)) {
    const far = cur.furthest || (Number.isFinite(Number(cur.ch)) ? { ch: cur.ch, page: cur.page || 0 } : null);
    // seen：打开过哪章记哪章，当前章并进本地副本（后端同口径，书页目录不用等刷新）
    const seen = seenChapters(cur);
    const next = Object.assign({}, cur, {
      ch: ctx.ch, page, resume: { ch: ctx.ch, page },
      furthest: isAhead(far, ctx.ch, page) ? { ch: ctx.ch, page } : far,
      seen: seen.includes(ctx.ch) ? seen : [...seen, ctx.ch].sort((a, b) => a - b),
    });
    const slug = ctx.slug;
    const ch = ctx.ch;
    // 存成功才改本地副本；没存上就别让书架以为存了（10/1 复核）并释放去重闸允许重试
    api.saveProgress(slug, ch, page).then((ok) => {
      if (ok) store.progress[slug] = next;
      else if (gate) gate.releaseOnFail(slug, ch, page);
    });
  }
  maybeFinish(ratio);
}

function saveProgress() {
  const el = ctx.root.querySelector(".read-body");
  if (!el) return;
  const ratio = Math.min(1, Math.max(0, (window.scrollY + window.innerHeight - el.offsetTop) / Math.max(1, el.offsetHeight)));
  const page = Math.min(ctx.pages - 1, Math.floor(ratio * ctx.pages));
  persistProgress(page, ratio);
}

function currentDefaultAnchor() {
  if (!ctx) return { pi: 0, offset: 0 };
  const ps = ctx.root.querySelectorAll(".read p[data-pi]");
  for (const p of ps) {
    const r = p.getBoundingClientRect();
    if (r.bottom > 80) return { pi: Number(p.dataset.pi) || 0, offset: 0 };
  }
  return { pi: 0, offset: 0 };
}

/** 读到已完结书最后一章末尾 → 标"读完"，书架上回到书脊（读完的书不该还封面朝外）。
 *  连载中的书读到最新章不算读完；导入的书没有连载标记，按完结算。 */
function maybeFinish(ratio) {
  const b = ctx.book;
  if (ratio < 0.97 || ctx.ch !== b.chapters.length - 1 || bookStatus(b) === "finished") return;
  if (isOurs(b) && serialTag(b) !== "完结") return;
  const slug = ctx.slug;
  api.setLibrary(slug, "finished").then((ok) => { if (ok) store.library[slug] = "finished"; });
}

export function disposeReader() {
  if (ctx) ctx.dispose();
  // 12/6：纸书加载态在 ctx 建好之前就挂了 body 类；中途换页（或出错）也要摘掉，别把纸书底色带到书架
  document.body.classList.remove("in-paper-reader");
  delete document.documentElement.dataset.paperBoot;
}

/** 章节题目组合（主人第三条）：章节有自己的题目 → 小字"第 N 章"、大字章节题；只有"第N章" → 大字用书名 */
function chapterMeta(book, ch) {
  const rawTitle = String(book.chapters[ch] || "");
  const onlyNo = /^第\s*[0-9一二三四五六七八九十百]+\s*[章节部分回]\s*$/.test(rawTitle.trim());
  return { heading: rawTitle.trim() && !onlyNo ? stripChapterNo(rawTitle) : book.title, chapLabelStr: chapterLabel(ch) };
}

/**
 * 12/6 纸书模式的加载态：和阅读页同一套外框（手机单页纸 / 电脑书桌 + 摊开的书），
 * 纸书底色纸纹、提示字用纸书宋体与墨色、放在版心起头的位置，不再先闪默认主题的「翻到这一章…」。
 */
function paperLoadingHtml(text, title = "") {
  const hint = `<div class="paper-loading-hint">${esc(text)}</div>`;
  return `<div class="paper-root paper-loading" data-paper-loading="1">
    <div class="paper-mobile-shell"><div class="paper-sheen"></div><div class="paper-book">
      <div class="folio-head"><span>${esc(title)}</span><span></span></div><div class="folio-line"></div>
      <div class="page-viewport"><section class="book-page-sheet">${hint}</section></div>
      <div class="folio-foot"><span></span></div>
    </div></div>
    <div class="paper-desktop-shell"><aside class="desk-left"></aside>
      <div class="spread-stage-wrap"><div class="spread-book"><div class="spread-static">
        <div class="spread-half"><div class="sp-page"><div class="sp-head"><span>${esc(title)}</span><span></span></div><div class="sp-line"></div><div class="sp-body"><div class="sp-grid-box">${hint}</div></div><div class="sp-foot"></div></div></div>
        <div class="spread-half"><div class="sp-page"><div class="sp-head"><span></span><span></span></div><div class="sp-line"></div><div class="sp-body"></div><div class="sp-foot"></div></div></div>
      </div><div class="spine-gutter"></div></div>
      <div class="spread-subhint" aria-hidden="true"><button type="button" tabindex="-1">‹ 上一页</button><span>·</span><button type="button" tabindex="-1">下一页 ›</button></div></div>
      <aside class="desk-right"></aside>
    </div>
  </div>`;
}

export async function renderReader(root, slug, ch, query, isCurrent = () => true) {
  // 纸书设置下：渲染占位之前就切到纸书外观（body 类同一任务里挂上，浏览器不会先画一帧默认主题）
  const paperWanted = getSettings().pageStyle === "paper";
  delete document.documentElement.dataset.paperBoot;
  if (paperWanted) {
    document.body.classList.add("in-paper-reader");
    root.innerHTML = paperLoadingHtml("翻到这一章…");
  } else {
    root.innerHTML = `<div class="loading label">翻到这一章…</div>`;
  }
  const failPage = (html) => {
    document.body.classList.remove("in-paper-reader");
    root.innerHTML = html;
  };
  // 章节素材清单和书目、正文并行取——正文插图要在首次生成 .read、恢复进度之前就位
  let mediaP = loadChapterMedia(slug, ch); // 纸书原地换章时换成新章的
  const book = await findBook(slug);
  if (!isCurrent()) return;
  if (!book || !(ch >= 0 && ch < book.chapters.length)) { failPage(`<div class="err">没找到这一章。<a href="#/">← 回书架</a></div>`); return; }
  if (paperWanted) { const h = root.querySelector(".paper-loading .folio-head span"); if (h) h.textContent = book.title; }
  let annosReady = false;
  const annosP = loadBookAnnotations(book).then((loaded) => { annosReady = loaded; return loaded; });
  let chapter;
  try { chapter = await api.chapter(slug, ch); } catch (e) {
    if (isCurrent()) failPage(`<div class="err">这一章读不出来（${esc(e.message)}）。<a href="#/book/${encodeURIComponent(slug)}">← 回书页</a></div>`);
    return;
  }
  const paras = String(chapter.text || "").split("\n").map((s) => s.trim()).filter(Boolean);
  const media = await within(mediaP, FIG_WAIT_MS); // 清单 404/坏了 loadChapterMedia 给空的，正文照常
  if (!isCurrent()) return;
  if (!media) console.warn(`[正文插图] 素材清单 ${FIG_WAIT_MS}ms 内没到，本次正文先不放插图`);
  const figs = placeFigures(media ? media.images : [], paras.length, media ? media.base : "");
  ctx = { root, slug, ch, book, paras, figs, pages: paginateCount(paras), pending: null, panel: null, media: null, maxRatio: 0, progGate: createProgressGate() };
  const myCtx = ctx; // 异步回来的东西只认这一次阅读实例（复核：快速换书时旧响应不许挂进新页）
  if (bookStatus(book) === "unread") api.setLibrary(slug, "reading").then((ok) => { if (ok) store.library[slug] = "reading"; });
  markOpened(slug); // 最近打开（本机兜底，见 store.lastReadAt）
  const legend = `<span class="legend">${legendHtml()}</span>`;
  // 标题组合见 chapterMeta；右上角只留齿轮。纸书原地换章后 heading / chapLabelStr / mediaP / ch 会被改写
  let { heading, chapLabelStr } = chapterMeta(book, ch);

  // 12/6 纸书跨章原地卷页：给纸书阅读器取相邻章（与上面首章同一套：正文 + 插图清单限时等 + 横幅语音）
  async function loadChapterData(c) {
    const mP = loadChapterMedia(slug, c);
    const got = await api.chapter(slug, c);
    const ps = String(got.text || "").split("\n").map((x) => x.trim()).filter(Boolean);
    const m = await within(mP, FIG_WAIT_MS);
    const fg = placeFigures(m ? m.images : [], ps.length, m ? m.base : "");
    const meta = chapterMeta(book, c);
    return { paras: ps, figs: fg, media: m, mediaP: mP, heading: meta.heading, chapLabel: meta.chapLabelStr };
  }
  // 纸书阅读器原地换到相邻章：改 ctx（进度/批注/选字都认它）、地址栏用 pushState（不触发 hashchange，路由不重挂）
  function onPaperChapterChange(info) {
    if (ctx !== myCtx) return;
    ch = info.ch;
    heading = info.heading; chapLabelStr = info.chapLabel; mediaP = info.mediaP;
    query = {};
    Object.assign(ctx, {
      ch: info.ch, paras: info.paras, figs: info.figs, pages: paginateCount(info.paras),
      maxRatio: 0, pending: null,
    });
    try { history.pushState(history.state, "", readHash(slug, info.ch)); } catch (e) { /* 极老浏览器：地址栏不跟，功能照常 */ }
    markOpened(slug);
  }

  // 实时监听「页面风格」切换：保持当前章节和阅读位置原地切换默认 ↔ 纸书，不重拉接口
  let modeCleanup = () => {};
  function mountDefaultView(restoreAnchor, { skipInitialSave = false } = {}) {
    document.body.classList.remove("in-paper-reader");
    ctx.paper = null;
    const prev = ch > 0 ? `<a href="#/read/${encodeURIComponent(slug)}/${ch - 1}">← 上一章</a>` : `<a class="none">·</a>`;
    const next = ch + 1 < book.chapters.length ? `<a href="#/read/${encodeURIComponent(slug)}/${ch + 1}">下一章 →</a>` : `<a href="#/book/${encodeURIComponent(slug)}">回到书页 →</a>`;
    root.innerHTML = `
      <div class="read-page">
        <div class="read-topbar" id="read-topbar"><a href="#/">← 书架</a><span class="tb-sep">·</span><span class="tb-title">${esc(book.title)}</span><span class="tb-sep">·</span><span>第 ${ch + 1} 章</span></div>
        <aside class="read-side">
          <div class="label">${book.author ? esc(book.author) + " 著" : "导入的书"}</div>
          <div class="book-title serif"><a href="#/book/${encodeURIComponent(slug)}">${esc(book.title)}</a></div>
          ${tocHtml(book, ch)}
          <div class="label" style="margin-top:36px">这一章</div>
          <div class="stat">${statHtml()}</div>
        </aside>
        <section>
          <div class="read-top"><a class="label" href="#/book/${encodeURIComponent(slug)}">← ${esc(book.title)}</a><button type="button" class="gear" aria-label="阅读设置" title="阅读设置">⚙</button></div>
          <div class="read-body">
            <div class="chap-label">${esc(chapLabelStr)}</div>
            <h2>${esc(heading)}</h2>
            <div class="chap-media" hidden></div>
            <div class="read">${textHtml()}</div>
            <div class="read-nav">${prev}${next}</div>
            <div class="read-foot">${legend}<span class="pct">0%</span></div>
          </div>
        </section>
        <aside class="read-col" id="readcol"></aside>
        <button type="button" class="gear gear-desk" aria-label="阅读设置" title="阅读设置">⚙</button>
        <div class="pop" hidden><button type="button" data-kind="highlight">划线</button><button type="button" data-kind="thought">写想法</button></div>
        <nav class="tabbar">${tabbarHtml()}</nav>
      </div>`;
    const col = root.querySelector("#readcol");
    const desktop = () => window.matchMedia("(min-width: 900px)").matches;
    const initialTab = query.panel === "highlight" || query.panel === "thought" ? query.panel : null;
    if (desktop()) ctx.panel = mountPanel(col, { slug, curCh: ch, tab: initialTab || "thought", onJump, onSeen: () => {
      if (ctx === myCtx && !ctx.paper) root.querySelector(".tabbar").innerHTML = tabbarHtml();
    } });
    else if (initialTab) openPanelSheet(initialTab);
    root.querySelector(".read-side").addEventListener("click", (e) => { const li = e.target.closest("li[data-ch]"); if (li) goChapter(Number(li.dataset.ch)); });
    root.querySelector(".tabbar").addEventListener("click", (e) => {
      const b = e.target.closest("[data-open]"); if (!b) return;
      if (b.dataset.open === "shelf") { location.hash = "#/"; return; }
      if (b.dataset.open === "toc") openTocSheet(); else openPanelSheet(b.dataset.open);
    });
    root.querySelectorAll(".gear").forEach((g) => g.addEventListener("click", openSettings));
    root.querySelector(".pop").addEventListener("click", (e) => { const b = e.target.closest("[data-kind]"); if (b) compose(b.dataset.kind); });
    root.querySelector(".read").addEventListener("click", (e) => {
      const fig = e.target.closest(".read-fig img"); // 正文插图：点开看大图（与横幅同一个大图层）
      if (fig) { openLightbox(fig.currentSrc || fig.src); return; }
      const m = e.target.closest("mark[data-id], .hl-dot[data-id]"); if (!m) return;
      if (desktop()) {
        const it = col.querySelector(`.item[data-id="${CSS.escape(m.dataset.id)}"]`);
        if (it) { it.scrollIntoView({ block: "center", behavior: "smooth" }); it.classList.add("focus"); setTimeout(() => it.classList.remove("focus"), 1600); }
      } else {
        const a = store.annos[slug]?.[ch]?.annos.find((x) => x.id === m.dataset.id);
        openPanelSheet(a ? annoKind(a) : "thought");
      }
    });
    let selTimer = 0, scrollTimer = 0, lastY = window.scrollY;
    const onSel = () => { clearTimeout(selTimer); selTimer = setTimeout(showPop, 180); };
    const onScroll = () => {
      clearTimeout(scrollTimer); scrollTimer = setTimeout(saveProgress, 400);
      // 顶部常驻细条：往下读收起，往上轻轻一滑就冒出来（近顶不挡上面的书名行）
      const bar = root.querySelector(".read-topbar");
      const y = window.scrollY;
      if (bar) {
        if (y < 30) bar.classList.remove("show");
        else if (y < lastY - 6) bar.classList.add("show");
        else if (y > lastY + 6) bar.classList.remove("show");
      }
      lastY = y;
    };
    document.addEventListener("selectionchange", onSel);
    window.addEventListener("scroll", onScroll, { passive: true });
    modeCleanup = () => {
      clearTimeout(selTimer);
      clearTimeout(scrollTimer);
      document.removeEventListener("selectionchange", onSel);
      window.removeEventListener("scroll", onScroll);
      if (myCtx.media) { myCtx.media.dispose(); myCtx.media = null; }
      myCtx.panel = null;
    };
    // 章节横幅 + 语音：有素材才显示，没有就一直 hidden、不占位（清单与上面插图是同一次请求）
    mediaP.then((m) => {
      if (ctx !== myCtx || ctx.paper || (!m.banner && !m.audio.length)) return;
      const slot = root.querySelector(".chap-media");
      if (!slot) return;
      slot.hidden = false;
      myCtx.media = mountChapterMedia(slot, { slug, ch, media: m });
    });
    // 回到上次读到的位置 / 跳到某条划线 / 从纸书切回的精确段落
    const p = store.progress[slug];
    requestAnimationFrame(() => {
      if (ctx !== myCtx || ctx.paper) return;
      if (restoreAnchor && Number.isInteger(restoreAnchor.pi)) {
        const targetP = root.querySelector(`.read p[data-pi="${restoreAnchor.pi}"]`);
        if (targetP) { targetP.scrollIntoView({ block: "start" }); if (!skipInitialSave) saveProgress(); return; }
      }
      if (query.a && flashMark(query.a)) { if (!skipInitialSave) saveProgress(); return; }
      if (p && p.ch === ch && p.page > 0) {
        const el = root.querySelector(".read-body");
        window.scrollTo(0, el.offsetTop + (p.page / ctx.pages) * el.offsetHeight - window.innerHeight * 0.6);
      }
      if (!skipInitialSave) saveProgress();
    });
  }

  function mountPaperView(restoreAnchor) {
    let fellBack = false;
    const fallbackToDefault = (_err, liveAnchor) => {
      if (fellBack || ctx !== myCtx) return;
      fellBack = true;
      const curAnchor = (ctx.paper && typeof ctx.paper.getAnchor === "function" ? ctx.paper.getAnchor() : null)
        || liveAnchor || restoreAnchor || null;
      modeCleanup();
      toast("纸书排版异常，已自动退回默认阅读页");
      mountDefaultView(curAnchor, { skipInitialSave: true });
    };
    try {
      ctx.paper = mountPaperReader({
        // 用 ctx 里的正文：纸书原地换过章、再切模式/兜底时，拿到的是当前章不是首章
        root, slug, ch, book, paras: ctx.paras, figs: ctx.figs, mediaP, query,
        heading, chapLabel: chapLabelStr,
        initialAnchor: restoreAnchor || null,
        goChapter,
        onSaveProgress: persistProgress,
        onOpenSettings: openSettings,
        onOpenToc: openTocSheet,
        onOpenPanelSheet: openPanelSheet,
        onFallback: fallbackToDefault,
        loadChapter: loadChapterData,
        onChapterChange: onPaperChapterChange,
      });
      modeCleanup = () => {
        if (myCtx.paper) { myCtx.paper.dispose(); myCtx.paper = null; }
      };
    } catch (err) {
      console.warn("[纸书模式] 启动失败，自动退回默认阅读页：", err);
      fallbackToDefault();
    }
  }

  function onPageStyleSwitch(e) {
    if (ctx !== myCtx || !e.detail || e.detail.id !== "pageStyle") return;
    const toPaper = e.detail.value === "paper";
    if (toPaper === !!ctx.paper) return;
    const anchor = ctx.paper ? ctx.paper.getAnchor() : currentDefaultAnchor();
    modeCleanup();
    if (toPaper) mountPaperView(anchor);
    else mountDefaultView(anchor);
  }
  window.addEventListener("nook:settings", onPageStyleSwitch);

  if (getSettings().pageStyle === "paper") mountPaperView(null);
  else mountDefaultView(null);

  ctx.dispose = () => {
    window.removeEventListener("nook:settings", onPageStyleSwitch);
    modeCleanup();
    document.body.classList.remove("in-paper-reader");
    closeSheet();
    ctx = null;
  };

  if (!annosReady) annosP.then((loaded) => {
    if (!loaded || ctx !== myCtx) return;
    if (ctx.paper) {
      ctx.paper.refreshAnnotations();
      if (query.a) ctx.paper.jumpToAnno(ch, query.a);
    } else {
      refreshAfterChange();
      if (query.a) flashMark(query.a);
    }
  });
}
