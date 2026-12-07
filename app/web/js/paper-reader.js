// 纸书模式阅读器（真实数据版）：
// - 手机单页跟手卷页 + 2 层悬浮 HUD（语音条常驻浮层内，收起不中断播放）
// - 电脑宽屏三栏书桌 + 双页真正双面印跟手翻页 + 独立固定书脊阴影层
// - 动态离屏测量分页（等字体加载、按章/字号/宽缓存、长章空闲分批、resize/字号切换按首字锚点落回）
// - 跨章连续翻页、跨页划线切片与句尾彩铅小斜撇、选字划线/写想法、1100 字桶进度双向换算
import { armFlipSound, playFlipSound as playFlipSynth, setFlipSoundFile } from "./flip-sound.js?v=v1";
import { chapterDateLabel, store, reloadChapterAnnos, bookUnread, annoKind } from "./store.js?v=v1";
import { esc, stripChapterNo, SITE, authorActor, toast, legendHtml } from "./people.js?v=v1";
import { mountPanel } from "./panel.js?v=v1";
import { openCompose } from "./compose.js?v=v1";
import { mountChapterMedia, openLightbox } from "./chapter-media.js?v=v1";
import { getSettings, setSetting } from "./settings.js?v=v1";
import { placeAnnos, resolveParaMarks } from "./anno-locate.js?v=v1";
import { drawMobileCurl, drawSpreadCurl } from "./paper-curl.js?v=v1";
import { createNeighborStore } from "./paper-neighbors.js?v=v1";
import { renderSlicedPara } from "./paper-marks.js?v=v1";
import {
  anchorToCharPos,
  buildChapterFlow,
  buildParaOffsets,
  computeGrid,
  createDomMeasurer,
  findPageByChar,
  landingIndex,
  legacyPageToTargetChar,
  makeCacheKey,
  pageFirstAnchor,
  pageToLegacyProgress,
  paginateIncremental,
  prefetchWanted,
} from "./paper-paginate.js?v=v1";

/* ---------- 同会话内存精确字符位（绝不写进 store.progress 或后端接口） ---------- */
const SESSION_CHAR_LIMIT = 32;
const sessionCharMap = new Map();

function rememberSessionChar(slug, ch, charPos) {
  if (!Number.isFinite(charPos) || charPos < 0) return;
  const key = `${slug}:${ch}`;
  if (sessionCharMap.has(key)) sessionCharMap.delete(key);
  sessionCharMap.set(key, charPos);
  if (sessionCharMap.size > SESSION_CHAR_LIMIT) {
    sessionCharMap.delete(sessionCharMap.keys().next().value);
  }
}

function recallSessionChar(slug, ch) {
  const key = `${slug}:${ch}`;
  return sessionCharMap.has(key) ? sessionCharMap.get(key) : null;
}

/* ---------- 翻页声（WebAudio 合成，见 flip-sound.js；首次手势后才建 AudioContext，仅翻页落定/边缘轻点/键盘/跨章播放） ---------- */
function playFlipSound() {
  if (getSettings().flipSound === "off") return;
  playFlipSynth();
}

/* ---------- 工具函数 ---------- */
async function waitForFonts(ms = 1500) {
  if (!document.fonts || !document.fonts.ready) return;
  let t = 0;
  try {
    await Promise.race([
      document.fonts.ready,
      new Promise((resolve) => { t = setTimeout(resolve, ms); }),
    ]);
  } finally {
    clearTimeout(t);
  }
}

function attachScrollReveal(el) {
  if (!el) return;
  let t = 0;
  el.addEventListener("scroll", () => {
    el.classList.add("is-scrolling");
    clearTimeout(t);
    t = setTimeout(() => el.classList.remove("is-scrolling"), 700);
  }, { passive: true });
}

/* ---------- 挂载纸书阅读器 ---------- */
// 12/6 跨章原地卷页：ch / paras / figs / mediaP / heading / chapLabel / query 这些「随章变化」的量
// 在换章时原地改写（参数绑定本身可重新赋值），外框 DOM 不重建。
// loadChapter(ch) 由 reader.js 提供：Promise<{paras, figs, media, mediaP, heading, chapLabel}>，取相邻章正文用；
// onChapterChange(info) 在原地换章落定、写进度之前回调，reader.js 借此改自己的 ctx 和地址栏。
export function mountPaperReader({
  root, slug, ch, book, paras, figs, mediaP, query,
  heading, chapLabel, initialAnchor,
  goChapter, onSaveProgress, onOpenSettings, onOpenToc, onOpenPanelSheet, onFallback,
  loadChapter, onChapterChange,
}) {
  let disposed = false;
  let failed = false;
  let pages = [];
  let paginationComplete = false;
  let curPageIdx = 0;     // 手机：当前页索引；电脑：当前跨页左页索引（偶数）
  let grid = null;
  let paginateGen = 0;    // 代际令牌：字体/resize/快切章时丢弃一切迟到分页结果
  let activePaginator = null;
  let measurer = null;
  let resizeObs = null;
  let mediaData = null;
  let audioMount = null;
  let panel = null;
  let pendingSel = null;
  let pendingFlashId = query.a || null;
  let pendingJumpChar = null;
  let wantEndOfChapter = query.end === "1";
  let lastAnchor = initialAnchor || null;
  let paraMarksCache = new Map();
  let deskDims = { halfW: 393, bookH: 780 };
  let lastIsDesktop = window.matchMedia("(min-width: 1024px)").matches;
  let lastBoxW = 0, lastBoxH = 0;

  function triggerFallback(err) {
    if (failed || disposed) return;
    failed = true;
    const liveAnchor = pages.length ? pageFirstAnchor(pages[curPageIdx]) : lastAnchor;
    console.warn("[纸书模式] 发生异常，自动退回默认阅读页（不写进度）：", err);
    cleanupAll();
    if (typeof onFallback === "function") onFallback(err, liveAnchor);
  }

  document.body.classList.add("in-paper-reader");
  setFlipSoundFile(SITE.flipSoundURL || "");
  armFlipSound();

  const isDesktop = () => window.matchMedia("(min-width: 1024px)").matches;
  const isNight = () => getSettings().paperTheme === "night";

  const headRightOf = (h, label) => (h === book.title ? label : h);
  let rightHeadTitle = headRightOf(heading, chapLabel);
  // 相邻章：上一章 / 下一章各一份预取好的正文 + 同一行格的分页（见 paper-neighbors.js）
  const nbStore = createNeighborStore({
    slug, chapterCount: book.chapters.length, loadChapter, headRightOf,
    isAlive: () => !disposed && !failed,
  });
  nbStore.remember(ch, { paras, figs, media: null, mediaP, heading, chapLabel });
  const legend = `<span class="legend">${legendHtml()}</span>`;
  const tocLis = book.chapters.map((t, i) => `<li class="${i === ch ? "cur" : ""}" data-ch="${i}"><span><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(stripChapterNo(t))}</span>${chapterDateLabel(book, i) ? `<span class="d">${esc(chapterDateLabel(book, i))}</span>` : ""}</li>`).join("");

  function hudTabsHtml() {
    const annos = store.annos[slug]?.[ch]?.annos || [];
    const n = (k) => annos.filter((a) => annoKind(a) === k).length;
    const has = (k) => bookUnread(slug, k).length > 0;
    return `<button type="button" data-hud-act="shelf">书架</button>
      <button type="button" data-hud-act="toc">目录</button>
      <button type="button" data-hud-act="highlight" class="${has("highlight") ? "has" : ""}">划线 ${n("highlight")}</button>
      <button type="button" data-hud-act="thought" class="${has("thought") ? "has" : ""}">想法 ${n("thought")}</button>`;
  }

  function marksFor(c, ps) {
    const map = new Map();
    const placed = placeAnnos(store.annos[slug]?.[c]?.annos || [], ps);
    for (let i = 0; i < ps.length; i++) {
      const m = resolveParaMarks(ps[i], placed, i);
      if (m.length) map.set(i, m);
    }
    return map;
  }
  function buildMarksMap() {
    paraMarksCache = marksFor(ch, paras);
  }
  buildMarksMap();

  // 渲染源：当前章或某个预取好的相邻章（卷页时上下两层可能分属两章）
  function curSrc() {
    return { ch, paras, pages, marks: paraMarksCache, headR: rightHeadTitle, complete: paginationComplete };
  }
  function nbSrc(nb) {
    if (!nb.marks) nb.marks = marksFor(nb.ch, nb.paras);
    return { ch: nb.ch, paras: nb.paras, pages: nb.pages, marks: nb.marks, headR: nb.headR, complete: nb.complete };
  }

  root.innerHTML = `
    <div class="paper-root">
      <!-- 手机端：单页纸书 + 跟手卷页 + 两层悬浮 HUD -->
      <div class="paper-mobile-shell" id="paperMobile">
        <div class="paper-sheen"></div>
        <div class="paper-book" id="paperBook">
          <div class="folio-head"><span id="mHeadL">${esc(book.title)}</span><span id="mHeadR">${esc(rightHeadTitle)}</span></div>
          <div class="folio-line"></div>
          <div class="page-viewport" id="mViewport">
            <section class="book-page-sheet" id="mSheet"></section>
          </div>
          <div class="folio-foot"><span id="mFoot">排版中…</span></div>
        </div>
        <div class="curl-stage" id="mCurlStage" hidden>
          <div class="curl-layer curl-under"><div class="curl-page-canvas" id="mCurlUnder"></div><div class="curl-under-shadow" id="mCurlUnderShadow"></div></div>
          <div class="curl-layer curl-front" id="mCurlFront"><div class="curl-page-canvas" id="mCurlFrontPage"></div><div class="curl-front-edge" id="mCurlFrontEdge"></div></div>
          <div class="curl-back-wrap"><div class="curl-back-plane" id="mCurlBackPlane"><div class="curl-back-content" id="mCurlBackContent"></div><div class="curl-back-shade" id="mCurlBackShade"></div></div></div>
        </div>
        <div class="hud-top">
          <a class="hud-back" href="#/book/${encodeURIComponent(slug)}">← 返回</a>
          <div class="hud-pager-inline">
            <button type="button" id="mBtnPrev" aria-label="上一页">‹</button>
            <span class="pg-ind" id="mHudInd">…</span>
            <button type="button" id="mBtnNext" aria-label="下一页">›</button>
          </div>
          <button type="button" class="hud-gear" id="mBtnGear" aria-label="阅读设置">⚙</button>
        </div>
        <div class="hud-bottom">
          <div class="hud-dock">
            <div class="paper-hud-audio paper-audio-host" id="mAudioSlot" hidden></div>
            <div class="hud-tabs" id="mHudTabs">${hudTabsHtml()}</div>
          </div>
        </div>
      </div>

      <!-- 电脑端：三栏书桌 + 双页真正双面印 -->
      <div class="paper-desktop-shell" id="paperDesktop">
        <button type="button" class="desk-restore-btn" id="dBtnRestore" title="退出专注阅读（Esc）">✕ 退出专注</button>
        <aside class="desk-left">
          <a class="desk-back" href="#/">← 回书架</a>
          <div class="desk-author">${book.author ? esc(book.author) + " 著" : "导入的书"}</div>
          <div class="desk-book-title"><a href="#/book/${encodeURIComponent(slug)}">${esc(book.title)}</a></div>
          <ul class="desk-toc" id="dToc">${tocLis}</ul>
          <div class="desk-stat">
            <span class="k">这一章</span>
            <div id="dStatLine">排版中…</div>
          </div>
          <div class="desk-audio-slot paper-audio-host" id="dAudioSlot" hidden></div>
          <div class="desk-controls">
            <button type="button" class="desk-pill" id="dBtnTheme">${isNight() ? "切日间" : "切夜间"}</button>
            <button type="button" class="desk-pill ${getSettings().flipSound !== "off" ? "on" : ""}" id="dBtnSound">${getSettings().flipSound !== "off" ? "翻页声" : "已静音"}</button>
            <button type="button" class="desk-pill" id="dBtnFocus">专注阅读</button>
            <button type="button" class="desk-pill" id="dBtnGear">设置</button>
          </div>
        </aside>
        <div class="spread-stage-wrap">
          <div class="spread-book" id="dSpreadBook">
            <div class="spread-static">
              <div class="spread-half" id="dLeft"></div>
              <div class="spread-half" id="dRight"></div>
            </div>
            <div class="spine-gutter"></div>
            <div class="sp-curl-stage" id="dCurlStage" hidden>
              <div class="sp-curl-under-left" id="dUnderLeft"></div>
              <div class="sp-curl-under-right" id="dUnderRight"></div>
              <div class="sp-curl-under-shadow" id="dUnderShadow"></div>
              <div class="sp-curl-front" id="dFront"><div id="dFrontInner"></div><div class="sp-curl-front-edge" id="dFrontEdge"></div></div>
              <div class="sp-curl-spine"></div>
              <div class="sp-curl-back-wrap" id="dBackWrap"><div class="sp-curl-back-plane" id="dBackPlane"><div id="dBackInner"></div><div class="sp-curl-back-shade" id="dBackShade"></div></div></div>
            </div>
          </div>
          <div class="spread-subhint">
            <button type="button" id="dBtnPrev">‹ 上一页</button>
            <span id="dHintText">拖动书角或点两侧翻页 · ← → 键可翻页</span>
            <button type="button" id="dBtnNext">下一页 ›</button>
          </div>
        </div>
        <aside class="desk-right">
          <div class="desk-right-panel" id="dPanelHost"></div>
          <div class="desk-legend">${legend}</div>
        </aside>
      </div>

      <div class="pop" id="paperPop" hidden><button type="button" data-kind="highlight">划线</button><button type="button" data-kind="thought">写想法</button></div>
    </div>`;

  const paperRoot = root.querySelector(".paper-root");
  const mobileEl = root.querySelector("#paperMobile");
  const paperBookEl = root.querySelector("#paperBook");
  const mViewport = root.querySelector("#mViewport");
  const mSheet = root.querySelector("#mSheet");
  const mFoot = root.querySelector("#mFoot");
  const mHudInd = root.querySelector("#mHudInd");
  const mBtnPrev = root.querySelector("#mBtnPrev");
  const mBtnNext = root.querySelector("#mBtnNext");
  const mHudTabs = root.querySelector("#mHudTabs");
  const mAudioSlot = root.querySelector("#mAudioSlot");

  const desktopEl = root.querySelector("#paperDesktop");
  const dSpreadBook = root.querySelector("#dSpreadBook");
  const dLeft = root.querySelector("#dLeft");
  const dRight = root.querySelector("#dRight");
  const dToc = root.querySelector("#dToc");
  const dStatLine = root.querySelector("#dStatLine");
  const dHintText = root.querySelector("#dHintText");
  const dBtnPrev = root.querySelector("#dBtnPrev");
  const dBtnNext = root.querySelector("#dBtnNext");
  let dPanelHost = root.querySelector("#dPanelHost");
  const dAudioSlot = root.querySelector("#dAudioSlot");
  const dBtnTheme = root.querySelector("#dBtnTheme");
  const dBtnSound = root.querySelector("#dBtnSound");
  const popEl = root.querySelector("#paperPop");

  attachScrollReveal(dToc);

  /* ---------- 渲染单页内容（手机 & 电脑共用同一套行格与真数据） ---------- */
  // src：渲染源（见 curSrc / nbSrc），缺省为当前章；跨章卷页时相邻章的页也走同一套渲染
  function buildGhostHtml(pg, src = curSrc()) {
    if (!pg || !pg.slots) return "";
    return pg.slots.map((s) => {
      if (s.type === "para") return `<p class="${s.cont ? "cont" : ""}">${esc(src.paras[s.pi].slice(s.start, s.end))}</p>`;
      return `<div style="height:${(s.rows || 1) * grid.lineHeight}px"></div>`;
    }).join("");
  }

  function buildPageInnerHtml(pg, ghostPg, src = curSrc()) {
    if (!pg) {
      const hasNext = src.ch + 1 < book.chapters.length;
      return `<div class="paper-tail-blank"><div class="tail-orn">◇</div><div>本章完</div>${hasNext ? `<button type="button" class="tail-next" data-next-ch="1">前往下一章 →</button>` : ""}</div>`;
    }
    const openerSlot = pg.slots.find((s) => s.type === "opener");
    const ghostTop = openerSlot ? openerSlot.rows * grid.lineHeight : 0;
    const bodyHtml = pg.slots.map((s) => {
      const h = (s.rows || 1) * grid.lineHeight;
      if (s.type === "opener") {
        return `<header class="paper-opener" style="height:${h}px"><div class="chap-num">${esc(s.label)}</div><h2>${esc(s.heading)}</h2></header>`;
      }
      if (s.type === "banner") {
        return `<figure class="paper-banner-slot" style="height:${h}px"><div class="fig-mask"></div><img src="${esc(s.src)}" alt="" data-zoom-src="${esc(s.src)}"></figure>`;
      }
      if (s.type === "figure") {
        return `<figure class="paper-figure" style="height:${h}px"><div class="fig-mask"></div><img src="${esc(s.fig.src)}" width="${s.fig.w}" height="${s.fig.h}" alt="" data-zoom-src="${esc(s.fig.src)}"></figure>`;
      }
      if (s.type === "empty") {
        return `<p class="empty">（本章为空）</p>`;
      }
      const marks = src.marks.get(s.pi) || [];
      return `<p data-pi="${s.pi}" data-start="${s.start}" class="${s.cont ? "cont" : ""}">${renderSlicedPara(src.paras[s.pi], marks, s.start, s.end)}</p>`;
    }).join("");
    const ghostHtml = ghostPg ? buildGhostHtml(ghostPg, src) : "";
    return `${ghostHtml ? `<div class="ghost-grid" aria-hidden="true" style="top:${ghostTop}px">${ghostHtml}</div>` : ""}<article class="front-prose">${bodyHtml}</article>`;
  }

  function syncFigMasksIn(container, hostSelector) {
    if (!container) return;
    container.querySelectorAll(".fig-mask").forEach((m) => {
      const r = m.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const host = hostSelector ? m.closest(hostSelector) : container;
      if (!host) return;
      const hr = host.getBoundingClientRect();
      m.style.backgroundPosition = `${-Math.round(r.left - hr.left)}px ${-Math.round(r.top - hr.top)}px`;
    });
  }

  function totalLabel(src = curSrc()) {
    return src.complete ? `${src.pages.length}` : `${src.pages.length}+`;
  }

  function buildSpreadPageNode(pgIdx, side, src = curSrc()) {
    const pgs = src.pages;
    const pg = pgIdx >= 0 && pgIdx < pgs.length ? pgs[pgIdx] : null;
    // 双面印背面透印：左页(2k)背面是 2k-1；右页(2k+1)背面是 2k+2
    const ghostIdx = side === "left" ? pgIdx - 1 : pgIdx + 1;
    const ghostPg = ghostIdx >= 0 && ghostIdx < pgs.length ? pgs[ghostIdx] : null;
    const el = document.createElement("div");
    el.className = "sp-page";
    const headHtml = side === "left"
      ? `<span>${esc(book.title)}</span><span></span>`
      : `<span></span><span>${esc(src.headR)}</span>`;
    const footText = pg ? `${pgIdx + 1} / ${totalLabel(src)}` : "";
    el.innerHTML = `
      <div class="sp-head">${headHtml}</div>
      <div class="sp-line"></div>
      <div class="sp-body"><div class="sp-grid-box">${buildPageInnerHtml(pg, ghostPg, src)}</div></div>
      <div class="sp-foot"><span>${esc(footText)}</span></div>`;
    return el;
  }

  function updateStatAndProgress(commitProgress = true) {
    if (failed || disposed || !pages.length) return;
    const desk = isDesktop();
    const visibleEnd = desk ? Math.min(pages.length - 1, curPageIdx + 1) : curPageIdx;
    const prog = pageToLegacyProgress(pages, visibleEnd, paras);
    // 只有分页完成或进度已确定时保存，避免半截页数把 isLast 误判成终页
    const safeProg = !paginationComplete && prog.isLast
      ? { page: Math.max(0, prog.page - 1), ratio: Math.min(0.95, prog.ratio), isLast: false }
      : prog;
    // 进度只在翻页真正落定后写；拖动中、弹回时、异常降级过程中绝不写进度
    if (commitProgress && !mCurl.active && !spCurl.active) {
      const pg = pages[curPageIdx];
      if (pg && Number.isFinite(pg.charStart)) rememberSessionChar(slug, ch, pg.charStart);
      onSaveProgress(safeProg.page, safeProg.ratio);
    }

    const pct = Math.round(safeProg.ratio * 100);
    if (desk) {
      const l = curPageIdx + 1;
      const r = Math.min(pages.length, curPageIdx + 2);
      const rangeStr = l === r ? `第 ${l} / ${totalLabel()} 页` : `第 ${l}–${r} / ${totalLabel()} 页`;
      const annos = store.annos[slug]?.[ch]?.annos || [];
      const h = annos.filter((a) => annoKind(a) === "highlight").length;
      dStatLine.innerHTML = `${rangeStr} · ${pct}%<br>划线 ${h} · 想法 ${annos.length - h}`;
      dHintText.textContent = `拖动书角或点两侧翻页 · ${rangeStr}`;
      dBtnPrev.disabled = curPageIdx === 0 && ch === 0;
      dBtnNext.disabled = curPageIdx + 2 >= pages.length && ch + 1 >= book.chapters.length;
    } else {
      const lbl = `${curPageIdx + 1} / ${totalLabel()}`;
      mFoot.textContent = lbl;
      mHudInd.textContent = `第 ${lbl} 页`;
      mBtnPrev.disabled = curPageIdx === 0 && ch === 0;
      mBtnNext.disabled = curPageIdx >= pages.length - 1 && ch + 1 >= book.chapters.length;
    }
  }

  function renderCurrentView(animate = false, commitProgress = true) {
    if (failed || disposed || !pages.length || !grid) return;
    try {
      const desk = isDesktop();
      if (desk) {
        curPageIdx = Math.max(0, Math.min(pages.length - 1, curPageIdx));
        curPageIdx = curPageIdx - (curPageIdx % 2); // 双页左页恒为偶数索引
        dLeft.innerHTML = "";
        dRight.innerHTML = "";
        dLeft.appendChild(buildSpreadPageNode(curPageIdx, "left"));
        dRight.appendChild(buildSpreadPageNode(curPageIdx + 1, "right"));
        requestAnimationFrame(() => syncFigMasksIn(dSpreadBook, ".spread-half"));
      } else {
        curPageIdx = Math.max(0, Math.min(pages.length - 1, curPageIdx));
        const pg = pages[curPageIdx];
        const ghostPg = curPageIdx + 1 < pages.length ? pages[curPageIdx + 1] : (curPageIdx > 0 ? pages[curPageIdx - 1] : null);
        mSheet.classList.remove("fade-in");
        mSheet.innerHTML = buildPageInnerHtml(pg, ghostPg);
        if (animate) { void mSheet.offsetWidth; mSheet.classList.add("fade-in"); }
        requestAnimationFrame(() => syncFigMasksIn(mobileEl, null));
      }
      lastAnchor = pageFirstAnchor(pages[curPageIdx]);
      updateStatAndProgress(commitProgress);
      if (pendingFlashId) {
        const id = pendingFlashId;
        if (flashMarkOnPage(id)) pendingFlashId = null;
      }
      maybePrefetch();
    } catch (err) {
      triggerFallback(err);
    }
  }

  function flashMarkOnPage(id) {
    const scope = isDesktop() ? dSpreadBook : mSheet;
    const ms = [...scope.querySelectorAll(`mark[data-id="${CSS.escape(id)}"]`)];
    if (!ms.length) return false;
    ms.forEach((m) => m.classList.add("flash"));
    setTimeout(() => ms.forEach((m) => m.classList.remove("flash")), 1600);
    return true;
  }

  function findAnnoCharPos(id) {
    const placed = placeAnnos(store.annos[slug]?.[ch]?.annos || [], paras);
    const a = placed.find((x) => x.id === id);
    if (!a) return -1;
    const pi = Number.isInteger(a.p) ? a.p : paras.findIndex((p) => p.includes(a.anchor));
    if (pi < 0) return -1;
    const marks = paraMarksCache.get(pi) || [];
    const hit = marks.find((m) => m.id === id);
    const { starts } = buildParaOffsets(paras);
    return starts[pi] + (hit ? hit.start : 0);
  }

  function jumpToAnno(targetCh, id) {
    if (targetCh !== ch) { goChapter(targetCh, id); return true; }
    const charPos = findAnnoCharPos(id);
    if (charPos < 0) return false;
    pendingFlashId = id;
    if (!pages.length || (!paginationComplete && pages[pages.length - 1].charEnd <= charPos)) {
      // 目标页尚未排到：记下目标字符位，待空闲分页覆盖到时自动翻页高亮
      pendingJumpChar = charPos;
      return true;
    }
    pendingJumpChar = null;
    const idx = findPageByChar(pages, charPos);
    curPageIdx = isDesktop() ? idx - (idx % 2) : idx;
    renderCurrentView(true, true);
    return true;
  }

  /* ---------- 跨章翻页辅助 ---------- */
  // 兜底：相邻章还没预取/排好时，退回原来的整页跳转（改 hash → 路由整页重挂）
  function stepPrevChapter() {
    if (ch > 0) { playFlipSound(); goChapter(ch - 1, null, { end: true }); return true; }
    toast("已经是第一章了");
    return false;
  }
  function stepNextChapter() {
    if (ch + 1 < book.chapters.length) { playFlipSound(); goChapter(ch + 1); return true; }
    toast("已经是最后一章了");
    return false;
  }

  /* ---------- 相邻章预取 + 预分页（12/6，取与排在 paper-neighbors.js） ---------- */
  function maybePrefetch() {
    if (disposed || failed || !grid || !pages.length) return;
    const want = prefetchWanted({
      curIdx: curPageIdx, pageCount: pages.length, complete: paginationComplete,
      desktop: isDesktop(), ch, chapterCount: book.chapters.length,
    });
    if (want.next) nbStore.ensure("next", ch, grid);
    if (want.prev) nbStore.ensure("prev", ch, grid);
  }

  /** 现在就能原地卷进去的相邻章；不能就返回 null（调用方退回整页跳转） */
  function readyNeighbor(dir) {
    return nbStore.ready(dir, isDesktop(), grid);
  }

  function markTocCurrent() {
    let curLi = null;
    dToc.querySelectorAll("li[data-ch]").forEach((li) => {
      const on = Number(li.dataset.ch) === ch;
      li.classList.toggle("cur", on);
      if (on) curLi = li;
    });
    // 只滚目录自己的滚动条，不用 scrollIntoView（会连带滚动外层）
    if (curLi && dToc.clientHeight) {
      const top = curLi.offsetTop - dToc.offsetTop;
      if (top < dToc.scrollTop || top + curLi.offsetHeight > dToc.scrollTop + dToc.clientHeight) {
        dToc.scrollTop = Math.max(0, top - dToc.clientHeight / 3);
      }
    }
  }

  /**
   * 原地换章（卷页动画落定时调用）：外框 DOM（顶栏/侧栏/纸张底/书桌）一个不动，
   * 只把「随章变化」的状态和局部 DOM 切到 nb 这一章，再交给 reader.js 改 ctx 与地址栏。
   */
  function switchChapter(nb, landIdx) {
    if (disposed || failed) return;
    const dir = nb.dir;
    if (!nbStore.isCurrent(nb) || !nb.pages.length) {
      // 卷页途中分页作废（转屏/改字号）：老老实实整页跳过去
      if (dir === "next") stepNextChapter(); else stepPrevChapter();
      return;
    }
    try {
      // 1) 收掉本章在跑的东西
      paginateGen++;
      if (activePaginator) { activePaginator.cancel(); activePaginator = null; }
      if (measurer) { measurer.dispose(); measurer = null; }
      if (audioMount) { audioMount.dispose(); audioMount = null; }
      mAudioSlot.innerHTML = ""; mAudioSlot.hidden = true;
      dAudioSlot.innerHTML = ""; dAudioSlot.hidden = true;
      popEl.hidden = true; pendingSel = null;
      // 旧章正文留在缓存（媒体用已到的那份），往回翻时直接从缓存排；接走 nb、另一边作废
      nbStore.remember(ch, { paras, figs, media: mediaData, mediaP, heading, chapLabel });
      nbStore.adopt(nb);

      // 2) 接管相邻章
      ch = nb.ch; paras = nb.paras; figs = nb.figs; mediaP = nb.mediaP;
      heading = nb.heading; chapLabel = nb.chapLabel; rightHeadTitle = nb.headR;
      mediaData = nb.media || null;
      pages = nb.pages; paginationComplete = !!nb.complete;
      curPageIdx = Math.max(0, Math.min(pages.length - 1, landIdx));
      if (isDesktop()) curPageIdx -= curPageIdx % 2;
      query = {};
      pendingFlashId = null; pendingJumpChar = null; wantEndOfChapter = false;
      lastAnchor = pageFirstAnchor(pages[curPageIdx]);
      paraMarksCache = nb.marks || marksFor(ch, paras);

      // 3) 随章变化的局部 DOM：眉题、目录高亮、HUD 计数、右栏批注面板
      root.querySelector("#mHeadR").textContent = rightHeadTitle;
      markTocCurrent();
      mHudTabs.innerHTML = hudTabsHtml();
      if (panel) remountDeskPanel();

      // 4) 先让 reader.js 把 ctx.ch 等改到新章、更新地址栏，再写进度（persistProgress 认 ctx.ch）
      if (typeof onChapterChange === "function") {
        onChapterChange({ ch, paras, figs, heading, chapLabel, mediaP });
      }
      renderCurrentView(false, true);

      // 5) 新章的语音条 / 迟到的横幅
      watchMedia();
      // 6) 相邻章当时只排了前几页：以当前页首字为锚接着排完（同行格同字体，版面不变）
      if (!paginationComplete) runPagination(true);
    } catch (err) {
      triggerFallback(err);
    }
  }

  /* ---------- 手机端跟手卷页状态机 ---------- */
  const mCurlStage = root.querySelector("#mCurlStage");
  const mCurlUnder = root.querySelector("#mCurlUnder");
  const mCurlUnderShadow = root.querySelector("#mCurlUnderShadow");
  const mCurlFront = root.querySelector("#mCurlFront");
  const mCurlFrontPage = root.querySelector("#mCurlFrontPage");
  const mCurlFrontEdge = root.querySelector("#mCurlFrontEdge");
  const mCurlBackPlane = root.querySelector("#mCurlBackPlane");
  const mCurlBackContent = root.querySelector("#mCurlBackContent");
  const mCurlBackShade = root.querySelector("#mCurlBackShade");

  const mCurl = {
    active: false, animating: false, dir: null,
    pointerId: null, startX: 0, startY: 0, lastX: 0, lastT: 0, vx: 0,
    fx: 393, fy: 852, startedDrag: false, rafId: 0, w: 393, h: 852,
    cross: null, // 跨章卷页时 = 相邻章 nb；章内为 null
  };

  function buildMobileCloneCanvas(pgIdx, src = curSrc()) {
    const pgs = src.pages;
    const pg = pgs[pgIdx];
    const ghostPg = pgIdx + 1 < pgs.length ? pgs[pgIdx + 1] : (pgIdx > 0 ? pgs[pgIdx - 1] : null);
    const wrap = document.createElement("div");
    wrap.className = "paper-book";
    wrap.innerHTML = `<div class="folio-head"><span>${esc(book.title)}</span><span>${esc(src.headR)}</span></div><div class="folio-line"></div><div class="page-viewport"><section class="book-page-sheet">${buildPageInnerHtml(pg, ghostPg, src)}</section></div><div class="folio-foot"><span>${pgIdx + 1} / ${totalLabel(src)}</span></div>`;
    return wrap;
  }

  // topSrc / underSrc：上层（被卷起的页）与下层（露出来的页）各自属于哪一章
  function mountMobileCurl(topIdx, underIdx, topSrc = curSrc(), underSrc = curSrc()) {
    const pr = mobileEl.getBoundingClientRect();
    mCurl.w = pr.width || 393;
    mCurl.h = pr.height || 852;
    mCurlBackPlane.style.width = `${mCurl.w}px`;
    mCurlBackPlane.style.height = `${mCurl.h}px`;
    mCurlUnder.innerHTML = "";
    mCurlFrontPage.innerHTML = "";
    mCurlBackContent.innerHTML = "";
    mCurlUnder.appendChild(buildMobileCloneCanvas(underIdx, underSrc));
    mCurlFrontPage.appendChild(buildMobileCloneCanvas(topIdx, topSrc));
    mCurlBackContent.appendChild(buildMobileCloneCanvas(topIdx, topSrc));
    mCurlStage.hidden = false;
    syncFigMasksIn(mCurlStage, ".curl-page-canvas, .curl-back-plane");
  }

  function unmountMobileCurl() {
    cancelAnimationFrame(mCurl.rafId);
    mCurl.active = false; mCurl.animating = false; mCurl.startedDrag = false; mCurl.cross = null;
    mCurlStage.hidden = true;
    mCurlUnder.innerHTML = ""; mCurlFrontPage.innerHTML = ""; mCurlBackContent.innerHTML = "";
  }


  const mCurlEls = { front: mCurlFront, backPlane: mCurlBackPlane, underShadow: mCurlUnderShadow, frontEdge: mCurlFrontEdge, backShade: mCurlBackShade };
  function renderMobileCurlAt(fx, fy, startY) {
    return drawMobileCurl(mCurlEls, mCurl.w, mCurl.h, fx, fy, startY, isNight());
  }

  // commit：null = 弹回不翻；数字 = 落到本章第几页；函数 = 落定后执行（跨章换章）
  function animateMobileCurlTo(targetFx, targetFy, commit) {
    mCurl.animating = true;
    const fx0 = mCurl.fx, fy0 = mCurl.fy, sy = mCurl.startY;
    const dur = Math.max(180, Math.min(340, Math.abs(targetFx - fx0) * 0.72));
    const t0 = performance.now();
    function tick(now) {
      if (disposed) return;
      const u = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - u, 3);
      mCurl.fx = fx0 + (targetFx - fx0) * e;
      mCurl.fy = fy0 + (targetFy - fy0) * e;
      renderMobileCurlAt(mCurl.fx, mCurl.fy, sy);
      if (u < 1) mCurl.rafId = requestAnimationFrame(tick);
      else {
        unmountMobileCurl();
        if (typeof commit === "function") {
          commit();
          playFlipSound();
        } else if (commit !== null && commit !== undefined) {
          curPageIdx = commit;
          renderCurrentView(false, true);
          playFlipSound();
        }
      }
    }
    mCurl.rafId = requestAnimationFrame(tick);
  }

  /** 手机端点按/按钮/键盘触发的跨章自动卷页（与拖角卷页同一套卷页层与落定逻辑） */
  function autoCurlMobileCross(dir, nb) {
    if (mCurl.animating || mCurl.active) return;
    if (mobileEl.classList.contains("hud-open")) setHud(false);
    if (dir === "next") {
      mountMobileCurl(curPageIdx, 0, curSrc(), nbSrc(nb));
      const W = mCurl.w, H = mCurl.h;
      mCurl.dir = "next"; mCurl.cross = nb; mCurl.active = true;
      mCurl.fx = W - 24; mCurl.fy = H - 40; mCurl.startY = H - 40;
      renderMobileCurlAt(mCurl.fx, mCurl.fy, mCurl.startY);
      animateMobileCurlTo(-6, H - 18, () => switchChapter(nb, 0));
    } else {
      const land = landingIndex("prev", false, nb.pages.length);
      mountMobileCurl(land, curPageIdx, nbSrc(nb), curSrc());
      const W = mCurl.w, H = mCurl.h;
      mCurl.dir = "prev"; mCurl.cross = nb; mCurl.active = true;
      mCurl.fx = 24; mCurl.fy = H - 40; mCurl.startY = H - 40;
      renderMobileCurlAt(mCurl.fx, mCurl.fy, mCurl.startY);
      animateMobileCurlTo(W, H, () => switchChapter(nb, land));
    }
  }

  /** 手机端「下一页 / 上一页」统一入口（点按、HUD 按钮、键盘） */
  function mobileNext() {
    if (mCurl.animating || mCurl.active) return;
    if (curPageIdx < pages.length - 1) { curPageIdx++; renderCurrentView(true); playFlipSound(); return; }
    if (!paginationComplete) return;
    const nb = readyNeighbor("next");
    if (nb) autoCurlMobileCross("next", nb); else stepNextChapter();
  }
  function mobilePrev() {
    if (mCurl.animating || mCurl.active) return;
    if (curPageIdx > 0) { curPageIdx--; renderCurrentView(true); playFlipSound(); return; }
    const nb = ch > 0 ? readyNeighbor("prev") : null;
    if (nb) autoCurlMobileCross("prev", nb); else stepPrevChapter();
  }

  function setHud(open) { mobileEl.classList.toggle("hud-open", open); }

  paperBookEl.addEventListener("pointerdown", (e) => {
    if (isDesktop() || mCurl.animating || (e.button !== undefined && e.button !== 0)) return;
    if (e.target.closest("[data-zoom-src]") || e.target.closest("[data-id]")) return;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    const pr = mobileEl.getBoundingClientRect();
    mCurl.pointerId = e.pointerId;
    mCurl.w = pr.width || 393; mCurl.h = pr.height || 852;
    mCurl.startX = mCurl.lastX = mCurl.fx = e.clientX - pr.left;
    mCurl.startY = mCurl.fy = e.clientY - pr.top;
    mCurl.lastT = performance.now(); mCurl.vx = 0; mCurl.startedDrag = false; mCurl.dir = null;
    try { paperBookEl.setPointerCapture(e.pointerId); } catch (err) {}
  });

  paperBookEl.addEventListener("pointermove", (e) => {
    if (mCurl.pointerId !== e.pointerId || mCurl.animating) return;
    const pr = mobileEl.getBoundingClientRect();
    const x = e.clientX - pr.left, y = e.clientY - pr.top;
    const dx = x - mCurl.startX, dy = y - mCurl.startY;
    const now = performance.now(), dt = Math.max(1, now - mCurl.lastT);
    mCurl.vx = 0.6 * mCurl.vx + 0.4 * ((x - mCurl.lastX) / dt);
    mCurl.lastX = x; mCurl.lastT = now;
    const inCorner = mCurl.startY > mCurl.h * 0.55 && (mCurl.startX > mCurl.w * 0.55 || mCurl.startX < mCurl.w * 0.45);
    if (!mCurl.startedDrag) {
      if (Math.hypot(dx, dy) < (inCorner ? 5 : 10)) return;
      if (!inCorner && Math.abs(dy) > Math.abs(dx) * 1.1) return;
      if (mobileEl.classList.contains("hud-open")) setHud(false);
      if (dx < -3 && curPageIdx < pages.length - 1) {
        mCurl.dir = "next"; mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(curPageIdx, curPageIdx + 1);
      } else if (dx > 3 && curPageIdx > 0) {
        mCurl.dir = "prev"; mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(curPageIdx - 1, curPageIdx);
      } else if (dx < -3 && curPageIdx >= pages.length - 1 && paginationComplete && readyNeighbor("next")) {
        // 本章末页往后拖：下层直接露出下一章第一页
        const nb = readyNeighbor("next");
        mCurl.dir = "next"; mCurl.cross = nb; mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(curPageIdx, 0, curSrc(), nbSrc(nb));
      } else if (dx > 3 && curPageIdx === 0 && ch > 0 && readyNeighbor("prev")) {
        // 本章首页往前拖：卷回来的是上一章最后一页
        const nb = readyNeighbor("prev");
        mCurl.dir = "prev"; mCurl.cross = nb; mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(landingIndex("prev", false, nb.pages.length), curPageIdx, nbSrc(nb), curSrc());
      } else if (dx < -38 && curPageIdx >= pages.length - 1 && paginationComplete) {
        mCurl.pointerId = null;
        stepNextChapter();
        return;
      } else if (dx > 38 && curPageIdx === 0) {
        mCurl.pointerId = null;
        stepPrevChapter();
        return;
      } else return;
    }
    mCurl.fx = x; mCurl.fy = y;
    renderMobileCurlAt(x, y, mCurl.startY);
  });

  paperBookEl.addEventListener("pointerup", (e) => {
    if (mCurl.pointerId !== e.pointerId) return;
    mCurl.pointerId = null;
    try { paperBookEl.releasePointerCapture(e.pointerId); } catch (err) {}
    if (mCurl.startedDrag && mCurl.active) {
      const t = Math.max(0, Math.min(1, (mCurl.w - mCurl.fx) / mCurl.w));
      const nb = mCurl.cross;
      if (mCurl.dir === "next") {
        (t > 0.45 || (mCurl.vx < -0.45 && t > 0.14))
          ? animateMobileCurlTo(-6, mCurl.h - 18, nb ? () => switchChapter(nb, 0) : curPageIdx + 1)
          : animateMobileCurlTo(mCurl.w, mCurl.h, null);
      } else {
        const land = nb ? landingIndex("prev", false, nb.pages.length) : 0;
        (t < 0.55 || (mCurl.vx > 0.45 && t < 0.86))
          ? animateMobileCurlTo(mCurl.w, mCurl.h, nb ? () => switchChapter(nb, land) : curPageIdx - 1)
          : animateMobileCurlTo(-6, mCurl.h - 18, null);
      }
      return;
    }
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    if (mobileEl.classList.contains("hud-open")) { setHud(false); return; }
    const r = paperBookEl.getBoundingClientRect();
    const ratio = (e.clientX - r.left) / r.width;
    if (ratio < 0.25) mobilePrev();
    else if (ratio > 0.75) mobileNext();
    else {
      setHud(true);
    }
  });

  paperBookEl.addEventListener("click", (e) => {
    if (mCurl.startedDrag || mCurl.active) return;
    const z = e.target.closest("[data-zoom-src]");
    if (z) { openLightbox(z.dataset.zoomSrc); return; }
    const m = e.target.closest("mark[data-id], .ink-mark[data-id]");
    if (m) {
      const a = (store.annos[slug]?.[ch]?.annos || []).find((x) => x.id === m.dataset.id);
      onOpenPanelSheet(a ? annoKind(a) : "thought");
    }
  });

  mBtnPrev.addEventListener("click", mobilePrev);
  mBtnNext.addEventListener("click", mobileNext);
  root.querySelector("#mBtnGear").addEventListener("click", onOpenSettings);
  mHudTabs.addEventListener("click", (e) => {
    const b = e.target.closest("[data-hud-act]"); if (!b) return;
    const act = b.dataset.hudAct;
    setHud(false);
    if (act === "shelf") { location.hash = "#/"; return; }
    if (act === "toc") onOpenToc(); else onOpenPanelSheet(act);
  });

  /* ---------- 电脑端双页双面印精确卷页状态机 ---------- */
  const dCurlStage = root.querySelector("#dCurlStage");
  const dUnderLeft = root.querySelector("#dUnderLeft");
  const dUnderRight = root.querySelector("#dUnderRight");
  const dUnderShadow = root.querySelector("#dUnderShadow");
  const dFront = root.querySelector("#dFront");
  const dFrontInner = root.querySelector("#dFrontInner");
  const dFrontEdge = root.querySelector("#dFrontEdge");
  const dBackWrap = root.querySelector("#dBackWrap");
  const dBackPlane = root.querySelector("#dBackPlane");
  const dBackInner = root.querySelector("#dBackInner");
  const dBackShade = root.querySelector("#dBackShade");

  const spCurl = {
    active: false, animating: false, dir: null, fromLeft: 0, toLeft: 2,
    pointerId: null, startX: 0, startY: 0, lastX: 0, lastT: 0, vx: 0,
    fx: 786, fy: 780, startedDrag: false, rafId: 0,
    cross: null, crossLand: 0, // 跨章卷页：相邻章 nb 与落脚左页
  };

  // fromLeft 属于当前章；toLeft 属于 toSrc（章内翻页 = 当前章，跨章 = 相邻章）
  function mountSpreadCurl(dir, fromLeft, toLeft, toSrc = curSrc()) {
    spCurl.dir = dir; spCurl.fromLeft = fromLeft; spCurl.toLeft = toLeft;
    const fromSrc = curSrc();
    dUnderLeft.innerHTML = ""; dUnderRight.innerHTML = "";
    dFrontInner.innerHTML = ""; dBackInner.innerHTML = "";
    dBackWrap.classList.toggle("dir-prev", dir === "prev");
    if (dir === "next") {
      dUnderLeft.appendChild(buildSpreadPageNode(fromLeft, "left", fromSrc));
      dUnderRight.appendChild(buildSpreadPageNode(toLeft + 1, "right", toSrc));
      dFront.style.left = `${deskDims.halfW}px`;
      dFrontInner.appendChild(buildSpreadPageNode(fromLeft + 1, "right", fromSrc));
      dBackInner.appendChild(buildSpreadPageNode(toLeft, "left", toSrc));
    } else {
      dUnderLeft.appendChild(buildSpreadPageNode(toLeft, "left", toSrc));
      dUnderRight.appendChild(buildSpreadPageNode(fromLeft + 1, "right", fromSrc));
      dFront.style.left = "0px";
      dFrontInner.appendChild(buildSpreadPageNode(fromLeft, "left", fromSrc));
      dBackInner.appendChild(buildSpreadPageNode(toLeft + 1, "right", toSrc));
    }
    dCurlStage.hidden = false;
    syncFigMasksIn(dCurlStage, ".sp-curl-under-left, .sp-curl-under-right, .sp-curl-front, .sp-curl-back-plane");
  }

  function unmountSpreadCurl() {
    cancelAnimationFrame(spCurl.rafId);
    spCurl.active = false; spCurl.animating = false; spCurl.startedDrag = false; spCurl.cross = null;
    dCurlStage.hidden = true;
    dUnderLeft.innerHTML = ""; dUnderRight.innerHTML = "";
    dFrontInner.innerHTML = ""; dBackInner.innerHTML = "";
  }


  const dCurlEls = { front: dFront, backPlane: dBackPlane, underShadow: dUnderShadow, frontEdge: dFrontEdge, backShade: dBackShade };
  function renderSpreadCurlAt(fx, fy, startY) {
    return drawSpreadCurl(dCurlEls, spCurl.dir, deskDims.halfW, deskDims.bookH, fx, fy, startY, isNight());
  }

  // commit：null = 弹回；数字 = 本章落脚左页；函数 = 落定后执行（跨章换章）
  function animateSpreadCurlTo(targetFx, targetFy, commit) {
    spCurl.animating = true;
    const fx0 = spCurl.fx, fy0 = spCurl.fy, sy = spCurl.startY;
    const dur = Math.max(190, Math.min(380, Math.abs(targetFx - fx0) * 0.55));
    const t0 = performance.now();
    function tick(now) {
      if (disposed) return;
      const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      spCurl.fx = fx0 + (targetFx - fx0) * e;
      spCurl.fy = fy0 + (targetFy - fy0) * e;
      renderSpreadCurlAt(spCurl.fx, spCurl.fy, sy);
      if (k < 1) spCurl.rafId = requestAnimationFrame(tick);
      else {
        unmountSpreadCurl();
        if (typeof commit === "function") {
          commit();
          playFlipSound();
        } else if (commit !== null && commit !== undefined) {
          curPageIdx = commit;
          renderCurrentView(false, true);
          playFlipSound();
        }
      }
    }
    spCurl.rafId = requestAnimationFrame(tick);
  }

  function flipSpreadNext() {
    if (spCurl.animating || spCurl.active) return;
    const W = deskDims.halfW * 2, H = deskDims.bookH;
    if (curPageIdx + 2 < pages.length) {
      mountSpreadCurl("next", curPageIdx, curPageIdx + 2);
      spCurl.active = true; spCurl.fx = W - 24; spCurl.fy = H - 50; spCurl.startY = H - 50;
      animateSpreadCurlTo(0, H - 12, curPageIdx + 2);
    } else if (paginationComplete) {
      const nb = readyNeighbor("next");
      if (!nb) { stepNextChapter(); return; }
      // 跨章：右页卷过去，背面是下一章第 1 页、底下露出第 2 页
      mountSpreadCurl("next", curPageIdx, 0, nbSrc(nb));
      spCurl.cross = nb; spCurl.crossLand = 0;
      spCurl.active = true; spCurl.fx = W - 24; spCurl.fy = H - 50; spCurl.startY = H - 50;
      animateSpreadCurlTo(0, H - 12, () => switchChapter(nb, 0));
    }
  }

  function flipSpreadPrev() {
    if (spCurl.animating || spCurl.active) return;
    const W = deskDims.halfW * 2, H = deskDims.bookH;
    if (curPageIdx - 2 >= 0) {
      mountSpreadCurl("prev", curPageIdx, curPageIdx - 2);
      spCurl.active = true; spCurl.fx = 24; spCurl.fy = H - 50; spCurl.startY = H - 50;
      animateSpreadCurlTo(W, H - 12, curPageIdx - 2);
    } else {
      const nb = ch > 0 ? readyNeighbor("prev") : null;
      if (!nb) { stepPrevChapter(); return; }
      // 跨章：左页卷回来，落在上一章最后一个跨页
      const land = landingIndex("prev", true, nb.pages.length);
      mountSpreadCurl("prev", curPageIdx, land, nbSrc(nb));
      spCurl.cross = nb; spCurl.crossLand = land;
      spCurl.active = true; spCurl.fx = 24; spCurl.fy = H - 50; spCurl.startY = H - 50;
      animateSpreadCurlTo(W, H - 12, () => switchChapter(nb, land));
    }
  }

  dSpreadBook.addEventListener("pointerdown", (e) => {
    if (!isDesktop() || spCurl.animating || (e.button !== undefined && e.button !== 0)) return;
    if (e.target.closest("[data-zoom-src]") || e.target.closest("[data-id]") || e.target.closest("[data-next-ch]")) return;
    const br = dSpreadBook.getBoundingClientRect();
    const x = e.clientX - br.left, y = e.clientY - br.top;
    const W = br.width, H = br.height;
    // 左右外缘 22% 或下角 30% 区域按下 → 进入卷页候选；中间正文留给用户自由选字划线
    const inFlipZone = x > W * 0.78 || x < W * 0.22 || (y > H * 0.72 && (x > W * 0.62 || x < W * 0.38));
    if (!inFlipZone) return;
    spCurl.pointerId = e.pointerId;
    spCurl.startX = spCurl.lastX = spCurl.fx = x;
    spCurl.startY = spCurl.fy = y;
    spCurl.lastT = performance.now(); spCurl.vx = 0;
    spCurl.startedDrag = false; spCurl.dir = null;
    try { dSpreadBook.setPointerCapture(e.pointerId); } catch (err) {}
  });

  dSpreadBook.addEventListener("pointermove", (e) => {
    if (spCurl.pointerId !== e.pointerId || spCurl.animating) return;
    const br = dSpreadBook.getBoundingClientRect();
    const x = e.clientX - br.left, y = e.clientY - br.top;
    const dx = x - spCurl.startX, dy = y - spCurl.startY;
    const now = performance.now(), dt = Math.max(1, now - spCurl.lastT);
    spCurl.vx = 0.6 * spCurl.vx + 0.4 * ((x - spCurl.lastX) / dt);
    spCurl.lastX = x; spCurl.lastT = now;
    if (!spCurl.startedDrag) {
      if (Math.hypot(dx, dy) < 6) return;
      if (dx < -2 && spCurl.startX > deskDims.halfW && curPageIdx + 2 < pages.length) {
        spCurl.startedDrag = spCurl.active = true;
        mountSpreadCurl("next", curPageIdx, curPageIdx + 2);
      } else if (dx > 2 && spCurl.startX < deskDims.halfW && curPageIdx - 2 >= 0) {
        spCurl.startedDrag = spCurl.active = true;
        mountSpreadCurl("prev", curPageIdx, curPageIdx - 2);
      } else if (dx < -2 && spCurl.startX > deskDims.halfW && curPageIdx + 2 >= pages.length && paginationComplete && readyNeighbor("next")) {
        const nb = readyNeighbor("next");
        spCurl.startedDrag = spCurl.active = true;
        spCurl.cross = nb; spCurl.crossLand = 0;
        mountSpreadCurl("next", curPageIdx, 0, nbSrc(nb));
      } else if (dx > 2 && spCurl.startX < deskDims.halfW && curPageIdx === 0 && ch > 0 && readyNeighbor("prev")) {
        const nb = readyNeighbor("prev");
        const land = landingIndex("prev", true, nb.pages.length);
        spCurl.startedDrag = spCurl.active = true;
        spCurl.cross = nb; spCurl.crossLand = land;
        mountSpreadCurl("prev", curPageIdx, land, nbSrc(nb));
      } else if (dx < -45 && spCurl.startX > deskDims.halfW && curPageIdx + 2 >= pages.length && paginationComplete) {
        spCurl.pointerId = null;
        stepNextChapter();
        return;
      } else if (dx > 45 && spCurl.startX < deskDims.halfW && curPageIdx === 0) {
        spCurl.pointerId = null;
        stepPrevChapter();
        return;
      } else return;
    }
    spCurl.fx = x; spCurl.fy = y;
    renderSpreadCurlAt(x, y, spCurl.startY);
  });

  dSpreadBook.addEventListener("pointerup", (e) => {
    if (spCurl.pointerId !== e.pointerId) return;
    spCurl.pointerId = null;
    try { dSpreadBook.releasePointerCapture(e.pointerId); } catch (err) {}
    const W = deskDims.halfW * 2, H = deskDims.bookH;
    if (spCurl.startedDrag && spCurl.active) {
      const nb = spCurl.cross, land = spCurl.crossLand;
      if (spCurl.dir === "next") {
        const u = (W - spCurl.fx) / W;
        (u > 0.45 || (spCurl.vx < -0.5 && u > 0.14))
          ? animateSpreadCurlTo(0, H - 12, nb ? () => switchChapter(nb, land) : curPageIdx + 2)
          : animateSpreadCurlTo(W, H, null);
      } else {
        const u = spCurl.fx / W;
        (u > 0.45 || (spCurl.vx > 0.5 && u > 0.14))
          ? animateSpreadCurlTo(W, H - 12, nb ? () => switchChapter(nb, land) : curPageIdx - 2)
          : animateSpreadCurlTo(0, H, null);
      }
      return;
    }
    const br = dSpreadBook.getBoundingClientRect();
    const ratio = (e.clientX - br.left) / br.width;
    if (ratio > 0.82) flipSpreadNext();
    else if (ratio < 0.18) flipSpreadPrev();
  });

  dSpreadBook.addEventListener("click", (e) => {
    if (spCurl.startedDrag || spCurl.active) return;
    if (e.target.closest("[data-next-ch]")) { flipSpreadNext(); return; }
    const z = e.target.closest("[data-zoom-src]");
    if (z) { openLightbox(z.dataset.zoomSrc); return; }
    const m = e.target.closest("mark[data-id], .ink-mark[data-id]");
    if (m && panel) {
      const id = m.dataset.id;
      const a = (store.annos[slug]?.[ch]?.annos || []).find((x) => x.id === id);
      if (a) panel.setTab(annoKind(a));
      requestAnimationFrame(() => {
        const it = dPanelHost.querySelector(`.item[data-id="${CSS.escape(id)}"]`);
        if (it) { it.scrollIntoView({ block: "center", behavior: "smooth" }); it.classList.add("focus"); setTimeout(() => it.classList.remove("focus"), 1600); }
      });
    }
  });

  dBtnPrev.addEventListener("click", flipSpreadPrev);
  dBtnNext.addEventListener("click", flipSpreadNext);
  dToc.addEventListener("click", (e) => { const li = e.target.closest("li[data-ch]"); if (li) goChapter(Number(li.dataset.ch)); });
  root.querySelector("#dBtnFocus").addEventListener("click", () => desktopEl.classList.add("focus-mode"));
  root.querySelector("#dBtnRestore").addEventListener("click", () => desktopEl.classList.remove("focus-mode"));
  root.querySelector("#dBtnGear").addEventListener("click", onOpenSettings);
  dBtnTheme.addEventListener("click", () => setSetting("paperTheme", isNight() ? "day" : "night"));
  dBtnSound.addEventListener("click", () => setSetting("flipSound", getSettings().flipSound === "off" ? "on" : "off"));

  /* ---------- 桌面右栏真批注面板 ---------- */
  function mountDeskPanel(tab = null) {
    if (panel) return;
    const initialTab = tab || (query.panel === "highlight" || query.panel === "thought" ? query.panel : "thought");
    panel = mountPanel(dPanelHost, {
      slug, curCh: ch, tab: initialTab,
      onJump: (targetCh, id) => jumpToAnno(targetCh, id),
      onSeen: () => { if (!disposed) mHudTabs.innerHTML = hudTabsHtml(); },
      onMutated: () => { if (!disposed) refreshAnnotations(); },
    });
    // 给 .panel 挂细滚动条显隐
    const observer = new MutationObserver(() => {
      const pEl = dPanelHost.querySelector(".panel");
      if (pEl && !pEl.dataset.scrollBound) { pEl.dataset.scrollBound = "1"; attachScrollReveal(pEl); }
    });
    observer.observe(dPanelHost, { childList: true });
    const firstPanel = dPanelHost.querySelector(".panel");
    if (firstPanel) { firstPanel.dataset.scrollBound = "1"; attachScrollReveal(firstPanel); }
    panel._obs = observer;
  }
  if (isDesktop()) mountDeskPanel();

  /** 换章后右栏面板跟到新章（curCh 在 mountPanel 里是定死的）：换一个干净的容器重挂，保留当前标签页 */
  function remountDeskPanel() {
    const onTab = dPanelHost.querySelector(".ptabs button.on");
    const tab = onTab && (onTab.dataset.tab === "highlight" || onTab.dataset.tab === "thought") ? onTab.dataset.tab : "thought";
    if (panel && panel._obs) panel._obs.disconnect();
    panel = null;
    const fresh = dPanelHost.cloneNode(false); // 不带子节点、不带旧 click 监听
    dPanelHost.replaceWith(fresh);
    dPanelHost = fresh;
    mountDeskPanel(tab);
  }

  /* ---------- 选字划线 / 写想法（严格限同一段落片段内，跨段或跨页片段直接拒绝） ---------- */
  function getPaperSelectionInfo() {
    const s = window.getSelection();
    if (!s || s.isCollapsed || !s.rangeCount) return null;
    const text = s.toString().trim();
    if (!text || text.length < 2 || text.length > 300) return null;
    const scope = isDesktop() ? dSpreadBook : mSheet;
    if (!scope.contains(s.anchorNode) || !scope.contains(s.focusNode)) return null;
    const range = s.getRangeAt(0);
    const startNode = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
    const endNode = range.endContainer.nodeType === 1 ? range.endContainer : range.endContainer.parentElement;
    const startP = startNode && startNode.closest ? startNode.closest("p[data-pi]") : null;
    const endP = endNode && endNode.closest ? endNode.closest("p[data-pi]") : null;
    // 起止不在同一个段落片段（跨段拖选或同段跨两页拖选）直接拒绝，不弹划线/想法浮条
    if (!startP || !endP || startP !== endP) return null;
    const p = Number(startP.dataset.pi);
    const pText = paras[p] || "";
    if (!pText.includes(text)) return null;
    const baseStart = Number(startP.dataset.start) || 0;
    const r = document.createRange();
    r.selectNodeContents(startP);
    r.setEnd(range.startContainer, range.startOffset);
    const off = baseStart + r.toString().length;
    let cnt = 0, pos = 0;
    for (;;) { const j = pText.indexOf(text, pos); if (j < 0 || j >= off) break; cnt++; pos = j + text.length; }
    return { text, p, o: cnt, rect: range.getBoundingClientRect() };
  }

  let selTimer = 0;
  function onSelChange() {
    clearTimeout(selTimer);
    selTimer = setTimeout(() => {
      if (disposed) return;
      const info = getPaperSelectionInfo();
      if (!info) { popEl.hidden = true; return; }
      pendingSel = info;
      popEl.hidden = false;
      popEl.style.setProperty("--pop-top", `${Math.max(20, info.rect.top - 44)}px`);
      popEl.style.setProperty("--pop-left", `${Math.max(16, Math.min(window.innerWidth - 150, info.rect.left))}px`);
    }, 180);
  }
  document.addEventListener("selectionchange", onSelChange);

  popEl.addEventListener("click", (e) => {
    const b = e.target.closest("[data-kind]"); if (!b || !pendingSel) return;
    const pend = pendingSel;
    const annoCh = ch; // 记下写批注时的章（之后原地换章也不串）
    popEl.hidden = true;
    window.getSelection()?.removeAllRanges();
    openCompose({
      slug, ch: annoCh, anchor: pend.text, p: pend.p, o: pend.o, kind: b.dataset.kind,
      book: { authorActor: authorActor(book) },
      onSaved: async () => {
        await reloadChapterAnnos(slug, annoCh);
        if (disposed || annoCh !== ch) return;
        refreshAnnotations();
      },
    });
  });

  function refreshAnnotations() {
    buildMarksMap();
    mHudTabs.innerHTML = hudTabsHtml();
    if (panel) panel.render();
    renderCurrentView(false);
  }

  /* ---------- 章节语音挂载（浮层/左栏，隐藏不销毁） ---------- */
  function attachAudioToCurrentHost() {
    if (!mediaData || !mediaData.audio || !mediaData.audio.length) return; // 换章时 mediaData 跟着换
    const host = isDesktop() ? dAudioSlot : mAudioSlot;
    const other = isDesktop() ? mAudioSlot : dAudioSlot;
    other.hidden = true;
    host.hidden = false;
    if (!audioMount) {
      audioMount = mountChapterMedia(host, {
        slug, ch,
        media: { banner: null, audio: mediaData.audio, images: [] },
      });
    } else if (other.firstChild && host !== other) {
      while (other.firstChild) host.appendChild(other.firstChild);
    }
  }

  /* ---------- 计算网格与启动（或重跑）分页 ---------- */
  function measureViewportGrid() {
    const fsKey = getSettings().fontSize || "m";
    if (isDesktop()) {
      const vw = window.innerWidth, vh = window.innerHeight;
      const sideSpace = vw <= 1360 ? (196 + 248 + 14 * 4) : (236 + 296 + 24 * 4);
      const maxSpreadW = Math.max(560, Math.min(786, vw - sideSpace));
      const halfW = Math.floor(maxSpreadW / 2);
      const bookH = Math.max(560, Math.min(780, vh - 76));
      deskDims = { halfW, bookH };
      paperRoot.style.setProperty("--desk-half-w", `${halfW}px`);
      paperRoot.style.setProperty("--desk-spread-w", `${halfW * 2}px`);
      paperRoot.style.setProperty("--desk-book-h", `${bookH}px`);
      const bodyW = halfW - 64;
      const bodyH = bookH - (41 + 1 + 20 + 66);
      const g = computeGrid(fsKey, bodyW, bodyH);
      paperRoot.style.setProperty("--paper-fs", `${g.fontSize}px`);
      paperRoot.style.setProperty("--paper-lh", `${g.lineHeight}px`);
      paperRoot.style.setProperty("--paper-grid-h", `${g.gridHeight}px`);
      return g;
    }
    const vr = mViewport.getBoundingClientRect();
    const bodyW = Math.max(200, (vr.width || window.innerWidth) - 56);
    const rawH = Math.max(300, (vr.height || (window.innerHeight - 120)) - 20);
    // 标准 m 档在手机上封顶 24 行（648px），保留与定稿 demo 一致的纸页呼吸留白
    const capH = fsKey === "m" ? Math.min(rawH, 648) : rawH;
    const g = computeGrid(fsKey, bodyW, capH);
    paperRoot.style.setProperty("--paper-fs", `${g.fontSize}px`);
    paperRoot.style.setProperty("--paper-lh", `${g.lineHeight}px`);
    paperRoot.style.setProperty("--paper-grid-h", `${g.gridHeight}px`);
    return g;
  }

  function computeInitialTargetChar() {
    if (wantEndOfChapter) return Number.MAX_SAFE_INTEGER;
    if (lastAnchor) return anchorToCharPos(lastAnchor, paras);
    if (pendingFlashId) {
      const charPos = findAnnoCharPos(pendingFlashId);
      if (charPos >= 0) return charPos;
    }
    const saved = store.progress[slug];
    // 同会话内存字符位优先精确恢复（不写进现役 progress 结构）；跨重开回退到 1100 字桶近似恢复
    const memChar = recallSessionChar(slug, ch);
    if (memChar !== null && (!saved || saved.ch === ch)) return memChar;
    if (saved && saved.ch === ch && saved.page > 0) {
      return legacyPageToTargetChar(saved.page, paras);
    }
    return 0;
  }

  async function runPagination(preserveAnchor = false) {
    if (disposed || failed) return;
    const gen = ++paginateGen; // 代际令牌：任何迟到异步回调一律丢弃
    if (preserveAnchor && pages.length) {
      lastAnchor = pageFirstAnchor(pages[curPageIdx]);
      wantEndOfChapter = false;
    }
    if (activePaginator) { activePaginator.cancel(); activePaginator = null; }
    if (measurer) { measurer.dispose(); measurer = null; }
    nbStore.drop(); // 行格要重算：相邻章的预分页作废，排完后按位置重新预取

    try {
      await waitForFonts(1500);
      if (disposed || failed || gen !== paginateGen) return;

      grid = measureViewportGrid();
      measurer = createDomMeasurer(grid);
      const openerRows = measurer.measureOpenerRows(chapLabel, heading);
      const bannerSrc = mediaData && mediaData.banner ? mediaData.banner : null;
      const flow = buildChapterFlow({
        chapterLabel: chapLabel,
        heading,
        paras,
        figs,
        banner: bannerSrc,
        openerRows,
        grid,
      });
      const cacheKey = makeCacheKey({
        slug, ch, grid, paras,
        banner: bannerSrc,
        figs,
        computedFontFamily: measurer.computedFontFamily,
        computedLineHeight: measurer.computedLineHeight,
      });
      const targetChar = computeInitialTargetChar();
      const bufferPages = isDesktop() ? 3 : 2;
      paginationComplete = false;

      activePaginator = paginateIncremental({
        cacheKey,
        flow,
        grid,
        measureLines: measurer.measureLines,
        targetChar: wantEndOfChapter ? Number.MAX_SAFE_INTEGER : targetChar,
        bufferPages,
        sliceMs: 10,
        onReady(snap, targetIdx, isDone) {
          if (disposed || failed || gen !== paginateGen) return;
          if (!snap.length) { triggerFallback(new Error("empty pagination result")); return; }
          pages = snap;
          paginationComplete = isDone;
          if (wantEndOfChapter && isDone) {
            curPageIdx = isDesktop() ? Math.max(0, pages.length - 1 - ((pages.length - 1) % 2)) : pages.length - 1;
            wantEndOfChapter = false;
          } else {
            curPageIdx = isDesktop() ? targetIdx - (targetIdx % 2) : targetIdx;
          }
          renderCurrentView(false, true);
        },
        onProgress(snap) {
          if (disposed || failed || gen !== paginateGen) return;
          pages = snap;
          if (pendingJumpChar !== null && pages.length && pages[pages.length - 1].charEnd > pendingJumpChar) {
            const idx = findPageByChar(pages, pendingJumpChar);
            pendingJumpChar = null;
            curPageIdx = isDesktop() ? idx - (idx % 2) : idx;
            renderCurrentView(true, true);
            return;
          }
          updateStatAndProgress(false);
        },
        onDone(full) {
          if (disposed || failed || gen !== paginateGen) return;
          if (measurer) { measurer.dispose(); measurer = null; }
          if (!full.length) { triggerFallback(new Error("empty pagination result")); return; }
          pages = full;
          paginationComplete = true;
          if (pendingJumpChar !== null) {
            const idx = findPageByChar(pages, pendingJumpChar);
            pendingJumpChar = null;
            curPageIdx = isDesktop() ? idx - (idx % 2) : idx;
            renderCurrentView(true, true);
          } else if (wantEndOfChapter) {
            curPageIdx = isDesktop() ? Math.max(0, pages.length - 1 - ((pages.length - 1) % 2)) : pages.length - 1;
            wantEndOfChapter = false;
            renderCurrentView(false, true);
          } else {
            updateStatAndProgress(true);
          }
          maybePrefetch();
        },
      });
    } catch (err) {
      if (gen === paginateGen) triggerFallback(err);
    }
  }

  /* ---------- 键盘、resize、设置变化监听 ---------- */
  function onKeyDown(e) {
    if (disposed) return;
    if (e.key === "Escape" && desktopEl.classList.contains("focus-mode")) {
      e.preventDefault();
      desktopEl.classList.remove("focus-mode");
      return;
    }
    const tag = e.target && e.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "ArrowRight" || e.key === "PageDown") {
      e.preventDefault();
      if (isDesktop()) flipSpreadNext();
      else mobileNext();
    } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
      e.preventDefault();
      if (isDesktop()) flipSpreadPrev();
      else mobilePrev();
    }
  }
  window.addEventListener("keydown", onKeyDown);

  let resizeTimer = 0;
  function scheduleRelayout() {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (disposed || failed) return;
      const w = Math.round(paperRoot.clientWidth || window.innerWidth);
      const h = Math.round(paperRoot.clientHeight || window.innerHeight);
      const nowDesk = isDesktop();
      if (w === lastBoxW && h === lastBoxH && nowDesk === lastIsDesktop) return;
      lastBoxW = w; lastBoxH = h;
      if (nowDesk !== lastIsDesktop) {
        lastIsDesktop = nowDesk;
        if (nowDesk) mountDeskPanel();
        attachAudioToCurrentHost();
      }
      runPagination(true);
    }, 220);
  }
  window.addEventListener("resize", scheduleRelayout);
  if (typeof ResizeObserver === "function") {
    resizeObs = new ResizeObserver(() => scheduleRelayout());
    resizeObs.observe(paperRoot);
  }

  function onSettingsChange(e) {
    if (disposed || failed) return;
    const { id } = e.detail || {};
    if (id === "paperTheme") {
      dBtnTheme.textContent = isNight() ? "切日间" : "切夜间";
      requestAnimationFrame(() => {
        syncFigMasksIn(dSpreadBook, ".spread-half");
        syncFigMasksIn(mobileEl, null);
      });
    } else if (id === "flipSound") {
      const on = getSettings().flipSound !== "off";
      dBtnSound.classList.toggle("on", on);
      dBtnSound.textContent = on ? "翻页声" : "已静音";
    } else if (id === "fontSize") {
      runPagination(true);
    }
  }
  window.addEventListener("nook:settings", onSettingsChange);

  // 章节媒体到达后：挂载语音条；若有横幅则在有需要时重分页补入横幅整格。
  // 原地换章后对新章再挂一次；回来时已经换到别的章就不认（myCh 守着）
  function watchMedia() {
    const myCh = ch;
    const p = mediaP;
    if (!p || typeof p.then !== "function") return;
    p.then((m) => {
      if (disposed || failed || !m || ch !== myCh) return;
      const hadBanner = !!(mediaData && mediaData.banner);
      mediaData = m;
      attachAudioToCurrentHost();
      if (m.banner && !hadBanner && pages.length) runPagination(true);
    });
  }
  watchMedia();

  function cleanupAll() {
    if (disposed) return;
    disposed = true;
    paginateGen++;
    clearTimeout(selTimer);
    clearTimeout(resizeTimer);
    unmountMobileCurl();
    unmountSpreadCurl();
    if (activePaginator) { activePaginator.cancel(); activePaginator = null; }
    if (measurer) { measurer.dispose(); measurer = null; }
    if (resizeObs) { resizeObs.disconnect(); resizeObs = null; }
    if (audioMount) { audioMount.dispose(); audioMount = null; }
    nbStore.drop();
    if (panel && panel._obs) { panel._obs.disconnect(); panel._obs = null; }
    panel = null;
    // 注意：翻页短音的 AudioContext 是全局单例，不在阅读器清理时关闭，避免跨章切页把刚触发的落页声截断
    document.removeEventListener("selectionchange", onSelChange);
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("resize", scheduleRelayout);
    window.removeEventListener("nook:settings", onSettingsChange);
    document.body.classList.remove("in-paper-reader");
  }

  // 启动首屏分页
  lastBoxW = Math.round(paperRoot.clientWidth || window.innerWidth);
  lastBoxH = Math.round(paperRoot.clientHeight || window.innerHeight);
  runPagination(false);

  return {
    refreshAnnotations,
    jumpToAnno,
    getAnchor() {
      return pages.length ? pageFirstAnchor(pages[curPageIdx]) : lastAnchor;
    },
    dispose: cleanupAll,
  };
}
