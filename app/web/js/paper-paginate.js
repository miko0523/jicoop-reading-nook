// 纸书模式动态分页引擎：同章一套行格、离屏实测折行、插图/横幅整格占位、
// 跨页划线切片（复用 anno-locate.js 共用解析器）、1100 字桶进度双向换算、
// 含正文/媒体/计算字体指纹的 LRU 缓存与长章空闲分批计算。
import { placeAnnos, resolveParaMarks, sliceMarks } from "./anno-locate.js?v=v1";

export { placeAnnos, resolveParaMarks, resolveParaMarks as computeParaMarks, sliceMarks };

export const PAGE_CHARS = 1100; // 与 reader.js / 旧阅读器同一逻辑页口径
export const PAPER_SERIF = '"Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", "SimSun", "PMingLiU", serif';

export const FONT_PRESETS = {
  s:  { fontSize: 13.5, lineHeight: 24 },
  m:  { fontSize: 15,   lineHeight: 27 },
  l:  { fontSize: 17,   lineHeight: 31 },
  xl: { fontSize: 19.5, lineHeight: 35 },
};

const NO_HEAD_PUNCT = new Set([..."，。！？、；：）》」』】”’…—,.!?;:)"]);
const CACHE_LIMIT = 16;
const pageCache = new Map();

/** 根据字号档位和可用版心高度计算统一行格参数。标准 m 档在 648px 版心恰好 24 行×27px。 */
export function computeGrid(fontSizeKey, bodyWidth, bodyHeight) {
  const preset = FONT_PRESETS[fontSizeKey] || FONT_PRESETS.m;
  const lh = preset.lineHeight;
  const rows = Math.max(8, Math.floor(Math.max(lh * 8, bodyHeight) / lh));
  return {
    fontSizeKey: FONT_PRESETS[fontSizeKey] ? fontSizeKey : "m",
    fontSize: preset.fontSize,
    lineHeight: lh,
    rows,
    bodyWidth: Math.max(160, Math.floor(bodyWidth)),
    gridHeight: rows * lh,
  };
}

/** 构造每段在全章累计字符里的起止位置 + 旧口径 1100 字总页数 */
export function buildParaOffsets(paras) {
  const starts = new Array(paras.length);
  const ends = new Array(paras.length);
  let total = 0;
  let legacyPages = 0;
  let bucket = 0;
  for (let i = 0; i < paras.length; i++) {
    const len = paras[i].length;
    starts[i] = total;
    total += len;
    ends[i] = total;
    bucket += len;
    if (bucket >= PAGE_CHARS) {
      legacyPages++;
      bucket = 0;
    }
  }
  return {
    starts,
    ends,
    totalChars: total,
    legacyPages: Math.max(1, legacyPages + (bucket ? 1 : 0)),
  };
}

/** 现役进度 page（0..legacyPages-1） → 全章目标字符位置 */
export function legacyPageToTargetChar(savedPage, paras) {
  const { totalChars, legacyPages } = buildParaOffsets(paras);
  if (!totalChars || !Number.isFinite(savedPage) || savedPage <= 0) return 0;
  const clamped = Math.min(legacyPages - 1, Math.max(0, Math.floor(savedPage)));
  return Math.min(totalChars - 1, Math.floor((clamped / legacyPages) * totalChars));
}

/** 纸书页码 → 现役 (page, ratio, isLast)，双页时传右页索引 */
export function pageToLegacyProgress(pages, visibleEndIndex, paras) {
  const { totalChars, legacyPages } = buildParaOffsets(paras);
  if (!pages.length) return { page: 0, ratio: 1, isLast: true };
  const idx = Math.min(pages.length - 1, Math.max(0, visibleEndIndex));
  const isLast = idx >= pages.length - 1;
  if (isLast || totalChars === 0) {
    return { page: legacyPages - 1, ratio: 1, isLast: true };
  }
  const pg = pages[idx];
  const endChar = Math.max(pg.charEnd || 0, pg.charStart || 0);
  const ratio = Math.min(1, Math.max(0, endChar / totalChars));
  const page = Math.min(legacyPages - 1, Math.floor(ratio * legacyPages));
  return { page, ratio, isLast: false };
}

/** 进度发送去重闸：记住最后一次已发出的 (slug, ch, page)，同值不重发；失败时释放允许重试 */
export function createProgressGate() {
  let lastKey = "";
  return {
    claim(slug, ch, page, saved) {
      if (saved && saved.ch === ch && saved.page === page) return false;
      const key = `${slug}|${ch}|${page}`;
      if (lastKey === key) return false;
      lastKey = key;
      return true;
    },
    releaseOnFail(slug, ch, page) {
      if (lastKey === `${slug}|${ch}|${page}`) lastKey = "";
    },
    reset() { lastKey = ""; },
  };
}

/** 从一页里取“第一个字”的锚点，用于字号变化/resize/切模式精确落回 */
export function pageFirstAnchor(page) {
  if (!page || !Array.isArray(page.slots)) return { pi: 0, offset: 0 };
  for (const s of page.slots) {
    if (s.type === "para") return { pi: s.pi, offset: s.start };
  }
  return { pi: Math.max(0, page.firstPi || 0), offset: 0 };
}

export function anchorToCharPos(anchor, paras) {
  if (!anchor || !paras.length) return 0;
  const { starts } = buildParaOffsets(paras);
  const pi = Math.min(paras.length - 1, Math.max(0, Number(anchor.pi) || 0));
  const off = Math.min(paras[pi].length, Math.max(0, Number(anchor.offset) || 0));
  return starts[pi] + off;
}

/** 找到覆盖指定字符位置的页索引 */
export function findPageByChar(pages, charPos) {
  if (!pages.length) return 0;
  if (!Number.isFinite(charPos) || charPos <= 0) return 0;
  for (let i = 0; i < pages.length; i++) {
    const p = pages[i];
    if (p.charEnd > charPos || (p.charStart <= charPos && charPos <= p.charEnd && p.hasText)) {
      return i;
    }
  }
  return pages.length - 1;
}

/** 确定性正文内容指纹（FNV-1a 32-bit）：章节修订改一字即失效旧缓存 */
export function textFingerprint(paras) {
  let h = 2166136261 >>> 0;
  const list = Array.isArray(paras) ? paras : [];
  let total = 0;
  for (let i = 0; i < list.length; i++) {
    const s = String(list[i] || "");
    total += s.length;
    h ^= 10; h = Math.imul(h, 16777619) >>> 0;
    for (let j = 0; j < s.length; j++) {
      h ^= s.charCodeAt(j);
      h = Math.imul(h, 16777619) >>> 0;
    }
  }
  return `${list.length}:${total}:${h.toString(36)}`;
}

/** 计算图片应占的整数行 */
export function figureRowSpan(fig, grid) {
  const w = Number(fig?.w) || 400;
  const h = Number(fig?.h) || 260;
  const drawW = Math.min(grid.bodyWidth * 0.9, w);
  const rawH = drawW * (h / Math.max(1, w));
  const maxH = Math.min(grid.lineHeight * 8, Math.floor(grid.gridHeight * 0.36));
  const clamped = Math.max(grid.lineHeight * 3, Math.min(rawH, maxH));
  return Math.max(3, Math.min(grid.rows - 2, Math.ceil(clamped / grid.lineHeight)));
}

/** 计算章节横幅（5:2）应占的整数行 */
export function bannerRowSpan(grid) {
  const rawH = Math.min(grid.bodyWidth * 0.4, grid.lineHeight * 6);
  return Math.max(3, Math.min(grid.rows - 4, Math.ceil(rawH / grid.lineHeight)));
}

/** 组装一章的逻辑排版流（章头 + 横幅 + 段落与插图） */
export function buildChapterFlow({ chapterLabel, heading, paras, figs, banner, openerRows = 3, grid }) {
  const items = [];
  const { starts } = buildParaOffsets(paras);
  items.push({
    type: "opener",
    label: chapterLabel || "",
    heading: heading || "",
    rows: Math.max(3, Math.min(grid.rows - 2, openerRows)),
    charPos: 0,
  });
  if (banner) {
    items.push({ type: "banner", src: banner, rows: bannerRowSpan(grid), charPos: 0 });
  }
  const slot0 = (figs && figs[0]) || [];
  for (const f of slot0) {
    items.push({ type: "figure", fig: f, rows: figureRowSpan(f, grid), charPos: 0 });
  }
  if (!paras.length) {
    items.push({ type: "empty", rows: 1, charPos: 0 });
    return items;
  }
  for (let i = 0; i < paras.length; i++) {
    items.push({ type: "para", pi: i, text: paras[i], charStart: starts[i] });
    const afterSlot = (figs && figs[i + 1]) || [];
    for (const f of afterSlot) {
      items.push({
        type: "figure",
        fig: f,
        rows: figureRowSpan(f, grid),
        charPos: starts[i] + paras[i].length,
      });
    }
  }
  return items;
}

const GRAPHEME_SEG = typeof Intl !== "undefined" && typeof Intl.Segmenter === "function"
  ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
  : null;

function isGraphemeExtender(cp) {
  return cp === 0xFE0E || cp === 0xFE0F || cp === 0x20E3
    || (cp >= 0x1F3FB && cp <= 0x1F3FF)
    || (cp >= 0x0300 && cp <= 0x036F)
    || (cp >= 0x1AB0 && cp <= 0x1AFF)
    || (cp >= 0x1DC0 && cp <= 0x1DFF)
    || (cp >= 0x20D0 && cp <= 0x20FF)
    || (cp >= 0xFE20 && cp <= 0xFE2F);
}

/** 无 Intl.Segmenter 时的兜底字形边界切分：保证不劈开代理对、变体选择符、肤色、组合附标与 ZWJ 序列 */
export function fallbackGraphemeBoundaries(text, start = 0) {
  const bounds = [start];
  const len = text.length;
  let i = start;
  while (i < len) {
    let cp = text.codePointAt(i);
    i += cp > 0xFFFF ? 2 : 1;
    // 旗帜区域指示符两两成对
    if (cp >= 0x1F1E6 && cp <= 0x1F1FF && i < len) {
      const nextCp = text.codePointAt(i);
      if (nextCp >= 0x1F1E6 && nextCp <= 0x1F1FF) i += 2;
    }
    while (i < len) {
      const nextCp = text.codePointAt(i);
      if (nextCp === 0x200D) {
        i += 1;
        if (i < len) {
          const joined = text.codePointAt(i);
          i += joined > 0xFFFF ? 2 : 1;
        }
      } else if (isGraphemeExtender(nextCp)) {
        i += nextCp > 0xFFFF ? 2 : 1;
      } else {
        break;
      }
    }
    bounds.push(i);
  }
  return bounds;
}

/** 返回 text 从 start 起所有合法字形边界的 UTF-16 下标数组 [start, b1, ..., text.length] */
export function graphemeBoundaries(text, start = 0) {
  if (start >= text.length) return [text.length];
  if (!GRAPHEME_SEG) return fallbackGraphemeBoundaries(text, start);
  const sub = start === 0 ? text : text.slice(start);
  const bounds = [start];
  for (const seg of GRAPHEME_SEG.segment(sub)) {
    bounds.push(start + seg.index + seg.segment.length);
  }
  return bounds;
}

/** 在字形边界上二分寻找剩余 remRows 行内能放下的最大切分点（绝不劈开代理对/VS/ZWJ） */
function findBestCut(text, start, remRows, isCont, measureLines) {
  const bounds = graphemeBoundaries(text, start);
  if (bounds.length <= 2) return bounds[bounds.length - 1];
  let lo = 1;
  let hi = bounds.length - 1;
  let bestIdx = 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const lines = measureLines(text.slice(start, bounds[mid]), isCont);
    if (lines <= remRows) {
      bestIdx = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  // 避头标点微调也只在合法字形边界上移动 ±1 步
  if (bestIdx < bounds.length - 1 && bestIdx > 1) {
    const nextGrapheme = text.slice(bounds[bestIdx], bounds[bestIdx + 1]);
    if (NO_HEAD_PUNCT.has(nextGrapheme)) {
      if (measureLines(text.slice(start, bounds[bestIdx + 1]), isCont) <= remRows) {
        bestIdx += 1;
      } else {
        bestIdx -= 1;
      }
    }
  }
  return bounds[Math.max(1, Math.min(bounds.length - 1, bestIdx))];
}

function makeEmptyPage(index) {
  return {
    index,
    slots: [],
    usedRows: 0,
    charStart: null,
    charEnd: 0,
    firstPi: null,
    lastPi: null,
    hasText: false,
  };
}

function finalizePage(pg, prevEndChar) {
  if (pg.charStart === null) {
    pg.charStart = prevEndChar;
    pg.charEnd = prevEndChar;
  }
  return pg;
}

/** 构造状态机分页器，支持同步一次性算完或按时间片异步分批算完 */
export function createPaginationStepper({ flow, grid, measureLines }) {
  const pages = [];
  let cur = makeEmptyPage(0);
  let prevEndChar = 0;
  let itemIdx = 0;
  let paraCursor = 0;
  let done = false;

  function flushPage() {
    if (!cur.slots.length && pages.length > 0) return;
    finalizePage(cur, prevEndChar);
    prevEndChar = Math.max(prevEndChar, cur.charEnd);
    pages.push(cur);
    cur = makeEmptyPage(pages.length);
  }

  function stepOne() {
    if (done) return false;
    if (itemIdx >= flow.length) {
      if (cur.slots.length || !pages.length) flushPage();
      done = true;
      return false;
    }
    const item = flow[itemIdx];
    const rem = grid.rows - cur.usedRows;

    if (item.type !== "para") {
      const need = Math.min(grid.rows, Math.max(1, item.rows || 1));
      if (need > rem && cur.slots.length > 0) {
        flushPage();
        return true;
      }
      cur.slots.push(item);
      cur.usedRows += need;
      if (cur.charStart === null && Number.isFinite(item.charPos)) {
        cur.charStart = item.charPos;
        cur.charEnd = Math.max(cur.charEnd, item.charPos);
      }
      itemIdx++;
      if (cur.usedRows >= grid.rows) flushPage();
      return true;
    }

    // 段落排布
    if (rem <= 0) {
      flushPage();
      return true;
    }
    const text = item.text;
    const isCont = paraCursor > 0;
    const restText = paraCursor === 0 ? text : text.slice(paraCursor);
    const totalLines = Math.max(1, measureLines(restText, isCont));
    if (totalLines <= rem) {
      const segStart = item.charStart + paraCursor;
      const segEnd = item.charStart + text.length;
      cur.slots.push({
        type: "para",
        pi: item.pi,
        start: paraCursor,
        end: text.length,
        cont: isCont,
        rows: totalLines,
      });
      cur.usedRows += totalLines;
      if (cur.charStart === null) cur.charStart = segStart;
      cur.charEnd = Math.max(cur.charEnd, segEnd);
      if (cur.firstPi === null) cur.firstPi = item.pi;
      cur.lastPi = item.pi;
      cur.hasText = true;
      itemIdx++;
      paraCursor = 0;
      if (cur.usedRows >= grid.rows) flushPage();
      return true;
    }

    // 剩余行放不下整段 → 二分切分
    const cut = findBestCut(text, paraCursor, rem, isCont, measureLines);
    const slice = text.slice(paraCursor, cut);
    const used = Math.min(rem, Math.max(1, measureLines(slice, isCont)));
    const segStart = item.charStart + paraCursor;
    const segEnd = item.charStart + cut;
    cur.slots.push({
      type: "para",
      pi: item.pi,
      start: paraCursor,
      end: cut,
      cont: isCont,
      rows: used,
    });
    cur.usedRows += used;
    if (cur.charStart === null) cur.charStart = segStart;
    cur.charEnd = Math.max(cur.charEnd, segEnd);
    if (cur.firstPi === null) cur.firstPi = item.pi;
    cur.lastPi = item.pi;
    cur.hasText = true;
    paraCursor = cut;
    if (paraCursor >= text.length) {
      itemIdx++;
      paraCursor = 0;
    }
    flushPage();
    return true;
  }

  return {
    stepOne,
    isDone: () => done,
    getPages: () => pages,
    getPendingCharEnd: () => (cur.slots.length ? cur.charEnd : prevEndChar),
  };
}

/** 同步全章分页（适合单元测试和短章） */
export function paginateSync(opts) {
  const stepper = createPaginationStepper(opts);
  while (stepper.stepOne()) { /* loop */ }
  return stepper.getPages();
}

/**
 * 分页缓存键：含章节、字号、版心宽/行数、正文内容指纹、横幅与插图清单指纹、
 * 以及浏览器实际计算后的 font-family 与 line-height。
 */
export function makeCacheKey({
  slug, ch, grid, paras, banner = null, figs = null,
  computedFontFamily = "", computedLineHeight = "",
}) {
  const textFp = paras ? textFingerprint(paras) : "";
  const figSig = figs
    ? figs.map((s, i) => (s && s.length ? `${i}:${s.map((f) => `${f.src || ""}@${f.w}x${f.h}`).join(",")}` : ""))
        .filter(Boolean).join(";")
    : "";
  const mediaSig = `${banner || ""}|${figSig}`;
  const fontSig = `${computedFontFamily || PAPER_SERIF}|${computedLineHeight || `${grid.lineHeight}px`}`;
  return `${slug}|${ch}|${grid.fontSizeKey}|${grid.bodyWidth}|${grid.rows}|${textFp}|${mediaSig}|${fontSig}`;
}

export function getCachedPages(key) {
  if (!pageCache.has(key)) return null;
  const val = pageCache.get(key);
  pageCache.delete(key);
  pageCache.set(key, val);
  return val;
}

export function setCachedPages(key, pages) {
  if (pageCache.has(key)) pageCache.delete(key);
  pageCache.set(key, pages);
  if (pageCache.size > CACHE_LIMIT) {
    const oldest = pageCache.keys().next().value;
    pageCache.delete(oldest);
  }
}

export function clearPageCache() {
  pageCache.clear();
}

function scheduleIdle(fn) {
  if (typeof requestIdleCallback === "function") {
    const id = requestIdleCallback(() => fn(), { timeout: 50 });
    return () => cancelIdleCallback(id);
  }
  const id = setTimeout(fn, 0);
  return () => clearTimeout(id);
}

/**
 * 异步分批分页（复核第 2 & 4 条）：
 * 1. 先查缓存，命中直接回 fullPages；
 * 2. 未命中则优先算出包含 targetChar (+ bufferPages) 的部分，立刻回调 onReady 出首屏；
 * 3. 剩余部分在空闲时间片分批算完，每片调 onProgress，结束后入缓存并调 onDone。
 */
export function paginateIncremental({
  cacheKey, flow, grid, measureLines,
  targetChar = 0, bufferPages = 2, sliceMs = 10,
  onReady, onProgress, onDone,
}) {
  const cached = cacheKey ? getCachedPages(cacheKey) : null;
  if (cached) {
    const targetIdx = findPageByChar(cached, targetChar);
    if (onReady) onReady(cached, targetIdx, true);
    if (onDone) onDone(cached);
    return { cancel() {} };
  }

  let cancelled = false;
  let cancelNext = null;
  const stepper = createPaginationStepper({ flow, grid, measureLines });
  let readyFired = false;

  const hasTargetReady = () => {
    if (stepper.isDone()) return true;
    const pages = stepper.getPages();
    if (!pages.length) return false;
    const last = pages[pages.length - 1];
    if (targetChar <= 0) return pages.length >= 1 + bufferPages;
    if (last.charEnd <= targetChar) return false;
    const idx = findPageByChar(pages, targetChar);
    return pages.length >= idx + 1 + bufferPages;
  };

  function runChunk() {
    if (cancelled) return;
    const now = typeof performance !== "undefined" ? () => performance.now() : () => Date.now();
    const start = now();
    // 首屏阶段给更宽容的预算，确保尽量一帧就出目标页；长章跳到末尾时也分片不锁死主线程
    const budget = readyFired ? sliceMs : Math.max(sliceMs, 24);
    let steps = 0;
    while (!stepper.isDone()) {
      stepper.stepOne();
      steps++;
      if (!readyFired && hasTargetReady()) break;
      if (steps >= 4 && now() - start >= budget) break;
    }
    if (cancelled) return;
    const snap = stepper.getPages().slice();
    if (!readyFired && (hasTargetReady() || stepper.isDone())) {
      readyFired = true;
      const targetIdx = findPageByChar(snap, targetChar);
      if (onReady) onReady(snap, targetIdx, stepper.isDone());
    } else if (readyFired && !stepper.isDone() && onProgress) {
      onProgress(snap);
    }

    if (stepper.isDone()) {
      if (cacheKey) setCachedPages(cacheKey, snap);
      if (onDone) onDone(snap);
    } else {
      cancelNext = scheduleIdle(runChunk);
    }
  }

  runChunk();
  return {
    cancel() {
      cancelled = true;
      if (cancelNext) { cancelNext(); cancelNext = null; }
    },
  };
}

/* ---------- 跨章原地翻页的纯逻辑（章与章之间也卷页，不再整页重挂） ---------- */

/** 相邻章落脚页：往后翻落在第一页；往前翻落在最后一页（双页时取最后一个跨页的左页，恒为偶数）。 */
export function landingIndex(dir, desktop, pageCount) {
  if (dir !== "prev" || pageCount <= 0) return 0;
  const last = pageCount - 1;
  return desktop ? last - (last % 2) : last;
}

/**
 * 预取好的相邻章能不能拿来原地卷页：
 * - 必须是同一套行格排出来的（换字号/转屏后旧分页作废）；
 * - 往后翻：手机有第一页就够；双页要有第一个跨页（两页）或整章已排完；
 * - 往前翻：要落到最后一页，必须整章排完。
 * 不能用就由调用方退回整页跳转。
 */
export function neighborUsable(nb, dir, desktop, grid) {
  if (!nb || nb.failed || !nb.ready || nb.grid !== grid) return false;
  const n = Array.isArray(nb.pages) ? nb.pages.length : 0;
  if (!n) return false;
  if (dir === "prev") return !!nb.complete;
  return desktop ? (n >= 2 || !!nb.complete) : true;
}

/**
 * 什么时候预取相邻章：本章排完且翻到最后几页时取下一章；在本章前两页时取上一章。
 * 返回 { next, prev } 两个布尔。
 */
export function prefetchWanted({ curIdx, pageCount, complete, desktop, ch, chapterCount }) {
  const tail = desktop ? 4 : 3;
  return {
    next: ch + 1 < chapterCount && !!complete && pageCount > 0 && curIdx >= pageCount - tail,
    prev: ch > 0 && pageCount > 0 && curIdx <= 1,
  };
}

/** 阅读页地址（与 reader.js goChapter 同一格式，不带 ?a= / ?end=）。 */
export function readHash(slug, ch) {
  return `#/read/${encodeURIComponent(slug)}/${ch}`;
}

/** 浏览器离屏测量盒：严格同宽、同宋体、同字号行高缩进，量前由调用方 await document.fonts.ready */
export function createDomMeasurer(grid) {
  const box = document.createElement("div");
  box.setAttribute("aria-hidden", "true");
  box.style.cssText = [
    "position:fixed",
    "left:-99999px",
    "top:0",
    `width:${grid.bodyWidth}px`,
    "visibility:hidden",
    "pointer-events:none",
    "contain:layout style",
    `font-family:${PAPER_SERIF}`,
    `font-size:${grid.fontSize}px`,
    `line-height:${grid.lineHeight}px`,
    "letter-spacing:0.015em",
    "text-align:justify",
    "word-break:break-all",
    "overflow-wrap:anywhere",
    "padding:0",
    "margin:0",
  ].join(";");
  const p = document.createElement("p");
  p.style.cssText = "margin:0;padding:0;font:inherit;line-height:inherit;text-align:inherit;";
  box.appendChild(p);
  document.body.appendChild(box);

  function measureLines(text, isCont) {
    p.style.textIndent = isCont ? "0" : "2em";
    p.textContent = text;
    const h = p.getBoundingClientRect().height;
    return Math.max(1, Math.round(h / grid.lineHeight));
  }

  function measureOpenerRows(label, heading) {
    const head = document.createElement("div");
    head.style.cssText = `width:${grid.bodyWidth}px;padding-top:4px;`;
    head.innerHTML = `<div style="font-size:10.5px;letter-spacing:.2em;line-height:18px;margin-bottom:4px;"></div><div style="font-family:var(--serif);font-size:21px;line-height:30px;font-weight:400;"></div>`;
    head.children[0].textContent = label || "";
    head.children[1].textContent = heading || "";
    box.appendChild(head);
    const h = head.getBoundingClientRect().height + 16;
    head.remove();
    return Math.max(3, Math.ceil(h / grid.lineHeight));
  }

  const cs = typeof getComputedStyle === "function" ? getComputedStyle(p) : null;
  const computedFontFamily = cs ? cs.fontFamily : PAPER_SERIF;
  const computedLineHeight = cs ? cs.lineHeight : `${grid.lineHeight}px`;

  function dispose() {
    box.remove();
  }

  return { measureLines, measureOpenerRows, computedFontFamily, computedLineHeight, dispose };
}
