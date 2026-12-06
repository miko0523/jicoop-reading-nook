// 纸书模式阅读器（真实数据版）：
// - 手机单页跟手卷页 + 2 层悬浮 HUD（语音条常驻浮层内，收起不中断播放）
// - 电脑宽屏三栏书桌 + 双页真正双面印跟手翻页 + 独立固定书脊阴影层
// - 动态离屏测量分页（等字体加载、按章/字号/宽缓存、长章空闲分批、resize/字号切换按首字锚点落回）
// - 跨章连续翻页、跨页划线切片与句尾彩铅小斜撇、选字划线/写想法、1100 字桶进度双向换算
import { armFlipSound, playFlipSound as playFlipSynth, setFlipSoundFile } from "./flip-sound.js?v=v1";
import { chapterDateLabel, store, reloadChapterAnnos, bookUnread, annoKind } from "./store.js?v=v1";
import { esc, stripChapterNo, PEOPLE, SITE, authorActor, toast, legendHtml } from "./people.js?v=v1";
import { mountPanel } from "./panel.js?v=v1";
import { openCompose } from "./compose.js?v=v1";
import { mountChapterMedia, openLightbox } from "./chapter-media.js?v=v1";
import { getSettings, setSetting } from "./settings.js?v=v1";
import { placeAnnos, resolveParaMarks, sliceMarks } from "./anno-locate.js?v=v1";
import {
  anchorToCharPos,
  buildChapterFlow,
  buildParaOffsets,
  computeGrid,
  createDomMeasurer,
  findPageByChar,
  legacyPageToTargetChar,
  makeCacheKey,
  pageFirstAnchor,
  pageToLegacyProgress,
  paginateIncremental,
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
function tint(hex, alpha) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex));
  if (!m) return hex;
  return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${alpha})`;
}

function slashMarkHtml(id, writers) {
  if (!writers || !writers.length) return "";
  const cols = writers.map((k) => (PEOPLE[k] || PEOPLE.user).color);
  if (cols.length >= 2) {
    return `<span class="ink-mark is-dual" data-id="${esc(id)}" title="查看想法"><span class="ink-mark-hit"><svg viewBox="0 0 18 14" fill="none" aria-hidden="true"><path d="M7.6 1.8 C6.4 4.8, 4.9 8.2, 2.8 11.4" stroke="${esc(cols[0])}" stroke-width="1.95" stroke-linecap="round"/><path d="M13.8 2.6 C12.5 5.6, 11.0 8.8, 9.2 12.0" stroke="${esc(cols[1])}" stroke-width="1.85" stroke-linecap="round"/></svg></span></span>`;
  }
  return `<span class="ink-mark" data-id="${esc(id)}" title="查看想法"><span class="ink-mark-hit"><svg viewBox="0 0 14 14" fill="none" aria-hidden="true"><path d="M9.6 1.8 C8.1 5.0, 6.2 8.4, 3.8 11.8" stroke="${esc(cols[0])}" stroke-width="1.95" stroke-linecap="round"/></svg></span></span>`;
}

function renderSlicedPara(paraText, marks, start, end) {
  const slice = paraText.slice(start, end);
  const segs = sliceMarks(marks, start, end);
  if (!segs.length) return esc(slice);
  let out = "";
  let pos = 0;
  for (const m of segs) {
    if (m.localStart > pos) out += esc(slice.slice(pos, m.localStart));
    const chunk = esc(slice.slice(m.localStart, m.localEnd));
    out += `<mark class="hl" data-id="${esc(m.id)}" style="--hl:${tint(m.color, .22)};--hl-flash:${tint(m.color, .40)}">${chunk}</mark>`;
    if (m.isTail && m.writers.length) out += slashMarkHtml(m.id, m.writers);
    pos = m.localEnd;
  }
  if (pos < slice.length) out += esc(slice.slice(pos));
  return out;
}

function clipRectByHalfPlane(w, h, mx, my, nx, ny) {
  const rect = [[0, 0], [w, 0], [w, h], [0, h]];
  const out = [];
  for (let i = 0; i < rect.length; i++) {
    const a = rect[i], b = rect[(i + 1) % rect.length];
    const da = (a[0] - mx) * nx + (a[1] - my) * ny;
    const db = (b[0] - mx) * nx + (b[1] - my) * ny;
    if (da >= 0) out.push(a);
    if ((da >= 0 && db < 0) || (da < 0 && db >= 0)) {
      const t = da / (da - db);
      out.push([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]);
    }
  }
  return out;
}

function polyToCss(pts) {
  if (!pts.length) return "polygon(0 0, 0 0, 0 0)";
  return "polygon(" + pts.map((p) => `${p[0].toFixed(2)}px ${p[1].toFixed(2)}px`).join(", ") + ")";
}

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
export function mountPaperReader({
  root, slug, ch, book, paras, figs, mediaP, query,
  heading, chapLabel, initialAnchor,
  goChapter, onSaveProgress, onOpenSettings, onOpenToc, onOpenPanelSheet, onFallback,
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

  const rightHeadTitle = heading === book.title ? chapLabel : heading;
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

  function buildMarksMap() {
    paraMarksCache = new Map();
    const placed = placeAnnos(store.annos[slug]?.[ch]?.annos || [], paras);
    for (let i = 0; i < paras.length; i++) {
      const m = resolveParaMarks(paras[i], placed, i);
      if (m.length) paraMarksCache.set(i, m);
    }
  }
  buildMarksMap();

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
  const dPanelHost = root.querySelector("#dPanelHost");
  const dAudioSlot = root.querySelector("#dAudioSlot");
  const dBtnTheme = root.querySelector("#dBtnTheme");
  const dBtnSound = root.querySelector("#dBtnSound");
  const popEl = root.querySelector("#paperPop");

  attachScrollReveal(dToc);

  /* ---------- 渲染单页内容（手机 & 电脑共用同一套行格与真数据） ---------- */
  function buildGhostHtml(pg) {
    if (!pg || !pg.slots) return "";
    return pg.slots.map((s) => {
      if (s.type === "para") return `<p class="${s.cont ? "cont" : ""}">${esc(paras[s.pi].slice(s.start, s.end))}</p>`;
      return `<div style="height:${(s.rows || 1) * grid.lineHeight}px"></div>`;
    }).join("");
  }

  function buildPageInnerHtml(pg, ghostPg) {
    if (!pg) {
      const hasNext = ch + 1 < book.chapters.length;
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
      const marks = paraMarksCache.get(s.pi) || [];
      return `<p data-pi="${s.pi}" data-start="${s.start}" class="${s.cont ? "cont" : ""}">${renderSlicedPara(paras[s.pi], marks, s.start, s.end)}</p>`;
    }).join("");
    const ghostHtml = ghostPg ? buildGhostHtml(ghostPg) : "";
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

  function totalLabel() {
    return paginationComplete ? `${pages.length}` : `${pages.length}+`;
  }

  function buildSpreadPageNode(pgIdx, side) {
    const pg = pgIdx >= 0 && pgIdx < pages.length ? pages[pgIdx] : null;
    // 双面印背面透印：左页(2k)背面是 2k-1；右页(2k+1)背面是 2k+2
    const ghostIdx = side === "left" ? pgIdx - 1 : pgIdx + 1;
    const ghostPg = ghostIdx >= 0 && ghostIdx < pages.length ? pages[ghostIdx] : null;
    const el = document.createElement("div");
    el.className = "sp-page";
    const headHtml = side === "left"
      ? `<span>${esc(book.title)}</span><span></span>`
      : `<span></span><span>${esc(rightHeadTitle)}</span>`;
    const footText = pg ? `${pgIdx + 1} / ${totalLabel()}` : "";
    el.innerHTML = `
      <div class="sp-head">${headHtml}</div>
      <div class="sp-line"></div>
      <div class="sp-body"><div class="sp-grid-box">${buildPageInnerHtml(pg, ghostPg)}</div></div>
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
  };

  function buildMobileCloneCanvas(pgIdx) {
    const pg = pages[pgIdx];
    const ghostPg = pgIdx + 1 < pages.length ? pages[pgIdx + 1] : (pgIdx > 0 ? pages[pgIdx - 1] : null);
    const wrap = document.createElement("div");
    wrap.className = "paper-book";
    wrap.innerHTML = `<div class="folio-head"><span>${esc(book.title)}</span><span>${esc(rightHeadTitle)}</span></div><div class="folio-line"></div><div class="page-viewport"><section class="book-page-sheet">${buildPageInnerHtml(pg, ghostPg)}</section></div><div class="folio-foot"><span>${pgIdx + 1} / ${totalLabel()}</span></div>`;
    return wrap;
  }

  function mountMobileCurl(topIdx, underIdx) {
    const pr = mobileEl.getBoundingClientRect();
    mCurl.w = pr.width || 393;
    mCurl.h = pr.height || 852;
    mCurlBackPlane.style.width = `${mCurl.w}px`;
    mCurlBackPlane.style.height = `${mCurl.h}px`;
    mCurlUnder.innerHTML = "";
    mCurlFrontPage.innerHTML = "";
    mCurlBackContent.innerHTML = "";
    mCurlUnder.appendChild(buildMobileCloneCanvas(underIdx));
    mCurlFrontPage.appendChild(buildMobileCloneCanvas(topIdx));
    mCurlBackContent.appendChild(buildMobileCloneCanvas(topIdx));
    mCurlStage.hidden = false;
    syncFigMasksIn(mCurlStage, ".curl-page-canvas, .curl-back-plane");
  }

  function unmountMobileCurl() {
    cancelAnimationFrame(mCurl.rafId);
    mCurl.active = false; mCurl.animating = false; mCurl.startedDrag = false;
    mCurlStage.hidden = true;
    mCurlUnder.innerHTML = ""; mCurlFrontPage.innerHTML = ""; mCurlBackContent.innerHTML = "";
  }

  function renderMobileCurlAt(fx, fy, startY) {
    const W = mCurl.w, H = mCurl.h;
    const clampedX = Math.max(0, Math.min(W, fx));
    const t = (W - clampedX) / W;
    let px = W - 2 * W * (0.52 * t + 0.48 * t * t);
    const lift = Math.max(0, (startY - fy) * 0.72) + Math.sin(Math.min(1, t) * Math.PI) * 34;
    let py = H - Math.max(8 * Math.min(1, t * 4), Math.min(H * 0.44, lift));
    const maxDiag = Math.hypot(W, H) - 1;
    const dTop = Math.hypot(px, py);
    if (dTop > maxDiag) { const k = maxDiag / dTop; px *= k; py *= k; }
    if (py > H - 0.5) py = H - 0.5;
    if (px > W - 1.5) px = W - 1.5;

    const vx = px - W, vy = py - H, len = Math.hypot(vx, vy);
    if (len < 1.5) {
      mCurlFront.style.clipPath = "none";
      mCurlBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
      mCurlUnderShadow.style.opacity = "0";
      mCurlFrontEdge.style.opacity = "0";
      return t;
    }
    const nx = vx / len, ny = vy / len, mx = (W + px) * 0.5, my = (H + py) * 0.5;
    const night = isNight();
    mCurlFront.style.clipPath = polyToCss(clipRectByHalfPlane(W, H, mx, my, nx, ny));
    const a = 1 - 2 * nx * nx, b = -2 * nx * ny, d = 1 - 2 * ny * ny, dot = mx * nx + my * ny;
    mCurlBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(W, H, mx, my, -nx, -ny));
    mCurlBackPlane.style.transform = `matrix(${a.toFixed(6)},${b.toFixed(6)},${b.toFixed(6)},${d.toFixed(6)},${(2 * dot * nx).toFixed(2)},${(2 * dot * ny).toFixed(2)})`;
    const angleDeg = Math.atan2(-ny, -nx) * 180 / Math.PI;
    const s = Math.sin(Math.max(0, Math.min(1, t)) * Math.PI);
    const castW = Math.round(32 + 34 * s);
    const underAlpha = (night ? 0.62 : 0.36) * Math.min(1, s * 1.4);
    mCurlUnderShadow.style.opacity = "1";
    mCurlUnderShadow.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1200px)`;
    mCurlUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "38,26,12"},${underAlpha.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "38,26,12"},${(underAlpha * 0.42).toFixed(3)}) ${Math.round(castW * 0.44)}px, transparent ${castW}px)`;
    const frontAlpha = (night ? 0.24 : 0.10) * s;
    mCurlFrontEdge.style.opacity = "1";
    mCurlFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1200px)`;
    mCurlFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "48,34,18"},${frontAlpha.toFixed(3)}) 0px, transparent 16px)`;
    const curlDepth = Math.max(26, Math.min(145, len * 0.48));
    mCurlBackShade.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1200px)`;
    mCurlBackShade.style.background = !night
      ? `linear-gradient(90deg, rgba(48,36,20,${(0.24 * s + 0.05).toFixed(3)}) 0px, rgba(255,253,246,${(0.46 * s + 0.08).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(255,252,244,${(0.16 * s).toFixed(3)}) ${Math.round(curlDepth * 0.62)}px, rgba(58,42,22,${(0.12 * s).toFixed(3)}) ${Math.round(curlDepth)}px, rgba(58,42,22,${(0.05 * s).toFixed(3)}) 100%)`
      : `linear-gradient(90deg, rgba(0,0,0,${(0.44 * s + 0.08).toFixed(3)}) 0px, rgba(242,232,212,${(0.10 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.30)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.64)}px, rgba(0,0,0,${(0.22 * s).toFixed(3)}) ${Math.round(curlDepth)}px, rgba(0,0,0,${(0.12 * s).toFixed(3)}) 100%)`;
    return t;
  }

  function animateMobileCurlTo(targetFx, targetFy, commitIdx) {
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
        const shouldCommit = commitIdx !== null;
        unmountMobileCurl();
        if (shouldCommit) {
          curPageIdx = commitIdx;
          renderCurrentView(false, true);
          playFlipSound();
        }
      }
    }
    mCurl.rafId = requestAnimationFrame(tick);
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
      if (mCurl.dir === "next") {
        (t > 0.45 || (mCurl.vx < -0.45 && t > 0.14))
          ? animateMobileCurlTo(-6, mCurl.h - 18, curPageIdx + 1)
          : animateMobileCurlTo(mCurl.w, mCurl.h, null);
      } else {
        (t < 0.55 || (mCurl.vx > 0.45 && t < 0.86))
          ? animateMobileCurlTo(mCurl.w, mCurl.h, curPageIdx - 1)
          : animateMobileCurlTo(-6, mCurl.h - 18, null);
      }
      return;
    }
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    if (mobileEl.classList.contains("hud-open")) { setHud(false); return; }
    const r = paperBookEl.getBoundingClientRect();
    const ratio = (e.clientX - r.left) / r.width;
    if (ratio < 0.25) {
      if (curPageIdx > 0) { curPageIdx--; renderCurrentView(true); playFlipSound(); }
      else stepPrevChapter();
    } else if (ratio > 0.75) {
      if (curPageIdx < pages.length - 1) { curPageIdx++; renderCurrentView(true); playFlipSound(); }
      else if (paginationComplete) stepNextChapter();
    } else {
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

  mBtnPrev.addEventListener("click", () => {
    if (curPageIdx > 0) { curPageIdx--; renderCurrentView(true); playFlipSound(); }
    else stepPrevChapter();
  });
  mBtnNext.addEventListener("click", () => {
    if (curPageIdx < pages.length - 1) { curPageIdx++; renderCurrentView(true); playFlipSound(); }
    else if (paginationComplete) stepNextChapter();
  });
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
  };

  function mountSpreadCurl(dir, fromLeft, toLeft) {
    spCurl.dir = dir; spCurl.fromLeft = fromLeft; spCurl.toLeft = toLeft;
    dUnderLeft.innerHTML = ""; dUnderRight.innerHTML = "";
    dFrontInner.innerHTML = ""; dBackInner.innerHTML = "";
    dBackWrap.classList.toggle("dir-prev", dir === "prev");
    if (dir === "next") {
      dUnderLeft.appendChild(buildSpreadPageNode(fromLeft, "left"));
      dUnderRight.appendChild(buildSpreadPageNode(toLeft + 1, "right"));
      dFront.style.left = `${deskDims.halfW}px`;
      dFrontInner.appendChild(buildSpreadPageNode(fromLeft + 1, "right"));
      dBackInner.appendChild(buildSpreadPageNode(toLeft, "left"));
    } else {
      dUnderLeft.appendChild(buildSpreadPageNode(toLeft, "left"));
      dUnderRight.appendChild(buildSpreadPageNode(fromLeft + 1, "right"));
      dFront.style.left = "0px";
      dFrontInner.appendChild(buildSpreadPageNode(fromLeft, "left"));
      dBackInner.appendChild(buildSpreadPageNode(toLeft + 1, "right"));
    }
    dCurlStage.hidden = false;
    syncFigMasksIn(dCurlStage, ".sp-curl-under-left, .sp-curl-under-right, .sp-curl-front, .sp-curl-back-plane");
  }

  function unmountSpreadCurl() {
    cancelAnimationFrame(spCurl.rafId);
    spCurl.active = false; spCurl.animating = false; spCurl.startedDrag = false;
    dCurlStage.hidden = true;
    dUnderLeft.innerHTML = ""; dUnderRight.innerHTML = "";
    dFrontInner.innerHTML = ""; dBackInner.innerHTML = "";
  }

  function renderSpreadCurlAt(fx, fy, startY) {
    const SP_W = deskDims.halfW, SP_H = deskDims.bookH, SPREAD_W = SP_W * 2;
    const night = isNight();
    const clampedX = Math.max(0, Math.min(SPREAD_W, fx));

    if (spCurl.dir === "next") {
      const u = (SPREAD_W - clampedX) / SPREAD_W;
      let px = clampedX - SP_W;
      const lift = Math.max(0, (startY - fy) * 0.65) + Math.sin(u * Math.PI) * 42;
      let py = SP_H - Math.max(6 * Math.min(1, u * 5), Math.min(SP_H * 0.42, lift));
      const dBot = Math.hypot(px, py - SP_H);
      if (dBot > SP_W - 0.5) { const k = (SP_W - 0.5) / dBot; px *= k; py = SP_H + (py - SP_H) * k; }
      const maxDiag = Math.hypot(SP_W, SP_H) - 1;
      const dTop = Math.hypot(px, py);
      if (dTop > maxDiag) { const k = maxDiag / dTop; px *= k; py *= k; }
      if (py > SP_H - 0.5) py = SP_H - 0.5;
      if (px > SP_W - 1.5) px = SP_W - 1.5;

      const vx = px - SP_W, vy = py - SP_H, len = Math.hypot(vx, vy);
      if (len < 1.5) {
        dFront.style.clipPath = "none"; dBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
        dUnderShadow.style.opacity = "0"; dFrontEdge.style.opacity = "0"; return u;
      }
      const nx = vx / len, ny = vy / len, mx = (SP_W + px) * 0.5, my = (SP_H + py) * 0.5;
      dFront.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, mx, my, nx, ny));
      dBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, SP_W - mx, my, nx, -ny));
      const r11 = 1 - 2 * nx * nx, r12 = -2 * nx * ny, r21 = r12, r22 = 1 - 2 * ny * ny;
      const dot = mx * nx + my * ny, rx = 2 * dot * nx, ry = 2 * dot * ny;
      dBackPlane.style.transform = `matrix(${(-r11).toFixed(6)},${(-r21).toFixed(6)},${r12.toFixed(6)},${r22.toFixed(6)},${(SP_W + r11 * SP_W + rx).toFixed(2)},${(r21 * SP_W + ry).toFixed(2)})`;

      const gmx = SP_W + mx, gmy = my;
      const angleDeg = Math.atan2(-ny, -nx) * 180 / Math.PI;
      const s = Math.sin(Math.max(0, Math.min(1, u)) * Math.PI);
      const castW = Math.round(36 + 38 * s);
      const underAlpha = (night ? 0.64 : 0.38) * Math.min(1, s * 1.45);
      dUnderShadow.style.opacity = "1";
      dUnderShadow.style.transform = `translate(${gmx.toFixed(1)}px,${gmy.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1100px)`;
      dUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "34,24,12"},${underAlpha.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "34,24,12"},${(underAlpha * 0.44).toFixed(3)}) ${Math.round(castW * 0.44)}px, transparent ${castW}px)`;

      const frontAlpha = (night ? 0.24 : 0.11) * s;
      dFrontEdge.style.opacity = "1";
      dFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1100px)`;
      dFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "44,32,16"},${frontAlpha.toFixed(3)}) 0px, transparent 18px)`;

      const bAngle = Math.atan2(-ny, nx) * 180 / Math.PI;
      const curlDepth = Math.max(30, Math.min(155, len * 0.44));
      dBackShade.style.transform = `translate(${(SP_W - mx).toFixed(1)}px,${my.toFixed(1)}px) rotate(${bAngle.toFixed(2)}deg) translate(0px,-1100px)`;
      dBackShade.style.background = !night
        ? `linear-gradient(90deg, rgba(46,34,18,${(0.24 * s + 0.04).toFixed(3)}) 0px, rgba(255,253,246,${(0.42 * s + 0.06).toFixed(3)}) ${Math.round(curlDepth * 0.26)}px, rgba(255,252,244,${(0.14 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(56,42,22,${(0.11 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`
        : `linear-gradient(90deg, rgba(0,0,0,${(0.42 * s + 0.06).toFixed(3)}) 0px, rgba(242,232,212,${(0.09 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(0,0,0,${(0.20 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`;
      return u;
    }

    const u = clampedX / SPREAD_W;
    let px = clampedX;
    const lift = Math.max(0, (startY - fy) * 0.65) + Math.sin(u * Math.PI) * 42;
    let py = SP_H - Math.max(6 * Math.min(1, u * 5), Math.min(SP_H * 0.42, lift));
    const dBot = Math.hypot(px - SP_W, py - SP_H);
    if (dBot > SP_W - 0.5) { const k = (SP_W - 0.5) / dBot; px = SP_W + (px - SP_W) * k; py = SP_H + (py - SP_H) * k; }
    const maxDiag = Math.hypot(SP_W, SP_H) - 1;
    const dTop = Math.hypot(px - SP_W, py);
    if (dTop > maxDiag) { const k = maxDiag / dTop; px = SP_W + (px - SP_W) * k; py *= k; }
    if (py > SP_H - 0.5) py = SP_H - 0.5;
    if (px < 1.5) px = 1.5;

    const vx = px, vy = py - SP_H, len = Math.hypot(vx, vy);
    if (len < 1.5) {
      dFront.style.clipPath = "none"; dBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
      dUnderShadow.style.opacity = "0"; dFrontEdge.style.opacity = "0"; return u;
    }
    const nx = vx / len, ny = vy / len, mx = px * 0.5, my = (SP_H + py) * 0.5;
    dFront.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, mx, my, nx, ny));
    dBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, SP_W - mx, my, nx, -ny));
    const r11 = 1 - 2 * nx * nx, r12 = -2 * nx * ny, r21 = r12, r22 = 1 - 2 * ny * ny;
    const dot = mx * nx + my * ny, rx = 2 * dot * nx, ry = 2 * dot * ny;
    dBackPlane.style.transform = `matrix(${(-r11).toFixed(6)},${(-r21).toFixed(6)},${r12.toFixed(6)},${r22.toFixed(6)},${(r11 * SP_W + rx).toFixed(2)},${(r21 * SP_W + ry).toFixed(2)})`;

    const angleDeg = Math.atan2(-ny, -nx) * 180 / Math.PI;
    const s = Math.sin(Math.max(0, Math.min(1, u)) * Math.PI);
    const castW = Math.round(36 + 38 * s);
    const underAlpha = (night ? 0.64 : 0.38) * Math.min(1, s * 1.45);
    dUnderShadow.style.opacity = "1";
    dUnderShadow.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1100px)`;
    dUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "34,24,12"},${underAlpha.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "34,24,12"},${(underAlpha * 0.44).toFixed(3)}) ${Math.round(castW * 0.44)}px, transparent ${castW}px)`;

    const frontAlpha = (night ? 0.24 : 0.11) * s;
    dFrontEdge.style.opacity = "1";
    dFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1100px)`;
    dFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "44,32,16"},${frontAlpha.toFixed(3)}) 0px, transparent 18px)`;

    const bAngle = Math.atan2(-ny, nx) * 180 / Math.PI;
    const curlDepth = Math.max(30, Math.min(155, len * 0.44));
    dBackShade.style.transform = `translate(${(SP_W - mx).toFixed(1)}px,${my.toFixed(1)}px) rotate(${bAngle.toFixed(2)}deg) translate(0px,-1100px)`;
    dBackShade.style.background = !night
      ? `linear-gradient(90deg, rgba(46,34,18,${(0.24 * s + 0.04).toFixed(3)}) 0px, rgba(255,253,246,${(0.42 * s + 0.06).toFixed(3)}) ${Math.round(curlDepth * 0.26)}px, rgba(255,252,244,${(0.14 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(56,42,22,${(0.11 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`
      : `linear-gradient(90deg, rgba(0,0,0,${(0.42 * s + 0.06).toFixed(3)}) 0px, rgba(242,232,212,${(0.09 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(0,0,0,${(0.20 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`;
    return u;
  }

  function animateSpreadCurlTo(targetFx, targetFy, commitLeftIdx) {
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
        const shouldCommit = commitLeftIdx !== null;
        unmountSpreadCurl();
        if (shouldCommit) {
          curPageIdx = commitLeftIdx;
          renderCurrentView(false, true);
          playFlipSound();
        }
      }
    }
    spCurl.rafId = requestAnimationFrame(tick);
  }

  function flipSpreadNext() {
    if (spCurl.animating) return;
    if (curPageIdx + 2 < pages.length) {
      const W = deskDims.halfW * 2, H = deskDims.bookH;
      mountSpreadCurl("next", curPageIdx, curPageIdx + 2);
      spCurl.active = true; spCurl.fx = W - 24; spCurl.fy = H - 50; spCurl.startY = H - 50;
      animateSpreadCurlTo(0, H - 12, curPageIdx + 2);
    } else if (paginationComplete) {
      stepNextChapter();
    }
  }

  function flipSpreadPrev() {
    if (spCurl.animating) return;
    if (curPageIdx - 2 >= 0) {
      const W = deskDims.halfW * 2, H = deskDims.bookH;
      mountSpreadCurl("prev", curPageIdx, curPageIdx - 2);
      spCurl.active = true; spCurl.fx = 24; spCurl.fy = H - 50; spCurl.startY = H - 50;
      animateSpreadCurlTo(W, H - 12, curPageIdx - 2);
    } else {
      stepPrevChapter();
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
      if (spCurl.dir === "next") {
        const u = (W - spCurl.fx) / W;
        (u > 0.45 || (spCurl.vx < -0.5 && u > 0.14))
          ? animateSpreadCurlTo(0, H - 12, curPageIdx + 2)
          : animateSpreadCurlTo(W, H, null);
      } else {
        const u = spCurl.fx / W;
        (u > 0.45 || (spCurl.vx > 0.5 && u > 0.14))
          ? animateSpreadCurlTo(W, H - 12, curPageIdx - 2)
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
    if (e.target.closest("[data-next-ch]")) { stepNextChapter(); return; }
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
  function mountDeskPanel() {
    if (panel) return;
    const initialTab = query.panel === "highlight" || query.panel === "thought" ? query.panel : "thought";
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
    popEl.hidden = true;
    window.getSelection()?.removeAllRanges();
    openCompose({
      slug, ch, anchor: pend.text, p: pend.p, o: pend.o, kind: b.dataset.kind,
      book: { authorActor: authorActor(book) },
      onSaved: async () => {
        await reloadChapterAnnos(slug, ch);
        if (disposed) return;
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
    if (!mediaData || !mediaData.audio || !mediaData.audio.length) return;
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
      else if (curPageIdx < pages.length - 1) { curPageIdx++; renderCurrentView(true); playFlipSound(); }
      else if (paginationComplete) stepNextChapter();
    } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
      e.preventDefault();
      if (isDesktop()) flipSpreadPrev();
      else if (curPageIdx > 0) { curPageIdx--; renderCurrentView(true); playFlipSound(); }
      else stepPrevChapter();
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

  // 章节媒体到达后：挂载语音条；若有横幅则在有需要时重分页补入横幅整格
  mediaP.then((m) => {
    if (disposed || failed || !m) return;
    const hadBanner = !!(mediaData && mediaData.banner);
    mediaData = m;
    attachAudioToCurrentHost();
    if (m.banner && !hadBanner && pages.length) runPagination(true);
  });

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
