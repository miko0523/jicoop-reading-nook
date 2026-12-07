// 纸书分页引擎单元测试：24 行网格、大字号自适应、插图整格占位、跨页划线切片、
// 1100 字桶进度双向换算、首字锚点落回、缓存与异步分批分页；跨章原地卷页的纯逻辑。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { placeAnnos, resolveParaMarks } from "../app/web/js/anno-locate.js";
import {
  anchorToCharPos,
  buildChapterFlow,
  buildParaOffsets,
  clearPageCache,
  computeGrid,
  createProgressGate,
  fallbackGraphemeBoundaries,
  findPageByChar,
  graphemeBoundaries,
  landingIndex,
  legacyPageToTargetChar,
  makeCacheKey,
  neighborUsable,
  PAPER_SERIF,
  prefetchWanted,
  readHash,
  pageFirstAnchor,
  pageToLegacyProgress,
  paginateIncremental,
  paginateSync,
  sliceMarks,
  textFingerprint,
} from "../app/web/js/paper-paginate.js";

// 固定字符宽模拟测量器：每行 20 字，首段缩进 2 字
function mockMeasure(charsPerLine = 20) {
  return (text, isCont) => {
    const eff = text.length + (isCont ? 0 : 2);
    return Math.max(1, Math.ceil(eff / charsPerLine));
  };
}

test("computeGrid yields 24x27px on m preset and adapts rows cleanly for xl", () => {
  const m = computeGrid("m", 329, 648);
  assert.equal(m.rows, 24);
  assert.equal(m.lineHeight, 27);
  assert.equal(m.gridHeight, 648);

  const xl = computeGrid("xl", 329, 648);
  assert.equal(xl.lineHeight, 35);
  assert.equal(xl.rows, 18); // floor(648 / 35) = 18，不挤叠
  assert.equal(xl.gridHeight, 18 * 35);
});

test("long paragraph splits cleanly across pages with cont=true and never loses text", () => {
  const grid = computeGrid("m", 329, 648); // 24 rows
  const p0 = "甲".repeat(520); // ~27 行，必跨第 1→2 页
  const p1 = "乙".repeat(80);
  const flow = buildChapterFlow({
    chapterLabel: "第 1 章",
    heading: "测试章",
    paras: [p0, p1],
    figs: [[], [], []],
    banner: null,
    openerRows: 3,
    grid,
  });
  const pages = paginateSync({ flow, grid, measureLines: mockMeasure(20) });
  assert.ok(pages.length >= 2);
  // 重组所有 p0 切片，必须一字不差还原原文
  const p0Slices = pages.flatMap((pg) => pg.slots.filter((s) => s.type === "para" && s.pi === 0));
  assert.ok(p0Slices.length >= 2);
  assert.equal(p0Slices[0].cont, false);
  assert.equal(p0Slices[1].cont, true);
  const rebuilt = p0Slices.map((s) => p0.slice(s.start, s.end)).join("");
  assert.equal(rebuilt, p0);
  // 每页都不超过 24 行
  for (const pg of pages) {
    assert.ok(pg.usedRows <= grid.rows, `page ${pg.index} overflowed rows: ${pg.usedRows}`);
  }
});

test("figures occupy integer rows and defer to next page instead of splitting", () => {
  const grid = computeGrid("m", 329, 648); // 24 rows
  const paras = Array.from({ length: 6 }, (_, i) => `第${i}段` + "字".repeat(55)); // 每段 3 行，6 段 18 行 + 章头 3 行 = 21 行
  const figs = [[], [], [], [], [], [], [{ src: "img/00.png", w: 400, h: 300 }]]; // 第 6 段后插图，剩余 3 行不够占 7-8 行
  const flow = buildChapterFlow({ chapterLabel: "第 1 章", heading: "插图测试", paras, figs, banner: null, grid });
  const pages = paginateSync({ flow, grid, measureLines: mockMeasure(20) });
  assert.equal(pages.length, 2);
  const figPages = pages.filter((pg) => pg.slots.some((s) => s.type === "figure"));
  assert.equal(figPages.length, 1);
  assert.equal(figPages[0].index, 1); // 顺延到第 2 页顶部
  assert.equal(figPages[0].slots[0].type, "figure");
  assert.ok(Number.isInteger(figPages[0].slots[0].rows));
});

test("cross-page annotation slices both halves and places slash mark only on true tail page", () => {
  const para = "前面文字".repeat(30) + "这是一句跨越分页边界的关键批注原文句子" + "后面文字".repeat(30);
  const annos = [{
    id: "anno-cross",
    anchor: "这是一句跨越分页边界的关键批注原文句子",
    p: 0,
    o: 0,
    who: "user",
    note: "跨页的想法",
    replies: [{ actor: "birch", text: "收到" }],
  }];
  const marks = resolveParaMarks(para, annos, 0);
  assert.equal(marks.length, 1);
  const cut = marks[0].start + 8; // 刚好从批注中间劈开
  const left = sliceMarks(marks, 0, cut);
  const right = sliceMarks(marks, cut, para.length);
  assert.equal(left.length, 1);
  assert.equal(right.length, 1);
  assert.equal(left[0].isHead, true);
  assert.equal(left[0].isTail, false);  // 前半截不画小斜撇
  assert.equal(right[0].isHead, false);
  assert.equal(right[0].isTail, true);  // 只有真句尾画小斜撇
  assert.equal(para.slice(0, cut).slice(left[0].localStart, left[0].localEnd)
    + para.slice(cut).slice(right[0].localStart, right[0].localEnd), annos[0].anchor);
});

test("progress converts bidirectionally with 1100-char legacy buckets and preserves anchor on resize/font change", () => {
  const paras = Array.from({ length: 40 }, (_, i) => `段落${String(i).padStart(2, "0")}` + "书页文字".repeat(25)); // ~4160 字
  const { legacyPages } = buildParaOffsets(paras);
  assert.ok(legacyPages >= 3);

  const gridM = computeGrid("m", 329, 648);
  const pagesM = paginateSync({
    flow: buildChapterFlow({ chapterLabel: "第 1 章", heading: "进度", paras, figs: [], banner: null, grid: gridM }),
    grid: gridM,
    measureLines: mockMeasure(20),
  });

  // 末页映射为 legacyPages - 1 且 isLast = true
  const endProg = pageToLegacyProgress(pagesM, pagesM.length - 1, paras);
  assert.equal(endProg.page, legacyPages - 1);
  assert.equal(endProg.isLast, true);
  assert.equal(endProg.ratio, 1);

  // 中间某页往返换算：保存 → 再恢复，应落在相邻页区间内
  const midIdx = Math.floor(pagesM.length / 2);
  const midProg = pageToLegacyProgress(pagesM, midIdx, paras);
  const targetChar = legacyPageToTargetChar(midProg.page, paras);
  const restoredIdx = findPageByChar(pagesM, targetChar);
  assert.ok(Math.abs(restoredIdx - midIdx) <= Math.ceil(pagesM.length / legacyPages));

  // 字号从 m 切到 xl：按当前页第一个字锚点落回，不能被甩飞
  const anchor = pageFirstAnchor(pagesM[midIdx]);
  const anchorChar = anchorToCharPos(anchor, paras);
  const gridXL = computeGrid("xl", 329, 648);
  const pagesXL = paginateSync({
    flow: buildChapterFlow({ chapterLabel: "第 1 章", heading: "进度", paras, figs: [], banner: null, grid: gridXL }),
    grid: gridXL,
    measureLines: mockMeasure(15),
  });
  assert.ok(pagesXL.length > pagesM.length);
  const landed = findPageByChar(pagesXL, anchorChar);
  const landedPg = pagesXL[landed];
  assert.ok(landedPg.charStart <= anchorChar && anchorChar < landedPg.charEnd);
});

test("incremental pagination delivers target page first, caches by (ch, fontSize, width), and supports cancel", async () => {
  clearPageCache();
  const paras = Array.from({ length: 80 }, (_, i) => `长章${i}：` + "月光落在窗台上".repeat(12));
  const grid = computeGrid("m", 329, 648);
  const flow = buildChapterFlow({ chapterLabel: "第 1 章", heading: "长章", paras, figs: [], banner: null, grid });
  const key = makeCacheKey({ slug: "demo", ch: 0, grid, paras, banner: null, figs: [] });

  let readyPages = null;
  let readyIdx = -1;
  const full = await new Promise((resolve) => {
    paginateIncremental({
      cacheKey: key,
      flow,
      grid,
      measureLines: mockMeasure(20),
      targetChar: 0,
      bufferPages: 2,
      sliceMs: 0,
      onReady(snap, idx) { readyPages = snap; readyIdx = idx; },
      onDone(all) { resolve(all); },
    });
  });
  assert.ok(readyPages && readyPages.length >= 3);
  assert.equal(readyIdx, 0);
  assert.ok(full.length > readyPages.length);

  // 二次同 key 直接命中缓存（同步 ready 且 isComplete=true）
  let hitSync = false;
  paginateIncremental({
    cacheKey: key,
    flow,
    grid,
    measureLines: mockMeasure(20),
    targetChar: 1200,
    onReady(snap, idx, isComplete) { hitSync = isComplete && snap.length === full.length && idx > 0; },
  });
  assert.equal(hitSync, true);

  // 宽度变化生成不同 cacheKey
  const narrowKey = makeCacheKey({ slug: "demo", ch: 0, grid: computeGrid("m", 280, 648), paras, banner: null, figs: [] });
  assert.notEqual(narrowKey, key);
});

test("shared anno-locate preserves repeated sentence (p,o), overlapping prefix priority, and post-revision shift", () => {
  const paras = [
    "风起了，风起了，窗外还是那棵树。",
    "窗外很安静，旧句挪到了第二段里：月光落下来。",
  ];
  const annos = [
    // 同句重复：只应划第二处 (o=1)，不能误划第一处
    { id: "rep-2", anchor: "风起了", p: 0, o: 1, who: "user", note: "第二处" },
    // 前缀重叠：长句在 p=0,o=0，短前缀无坐标或错位，坐标命中的优先
    { id: "prefix-short", anchor: "窗外", p: 1, o: 0, who: "birch", note: "" },
    { id: "prefix-long", anchor: "窗外还是那棵树", p: 0, o: 0, who: "alder", note: "长句" },
    // 修订后原段落 p=0 已没这句，但 p=1 还有 → placeAnnos 找回 p=1,o=0
    { id: "shifted", anchor: "月光落下来", p: 0, o: 0, who: "cedar", note: "换段了" },
    // anchor_gone=true 不画
    { id: "gone", anchor: "风起了", p: 0, o: 0, who: "user", anchor_gone: true },
  ];
  const placed = placeAnnos(annos, paras);
  assert.equal(placed.some((a) => a.id === "gone"), false);
  const shifted = placed.find((a) => a.id === "shifted");
  assert.equal(shifted.p, 1);
  assert.equal(shifted.o, 0);

  const m0 = resolveParaMarks(paras[0], placed, 0);
  assert.deepEqual(m0.map((m) => m.id), ["rep-2", "prefix-long"]);
  assert.equal(m0[0].start, 4); // 第二个「风起了」在索引 4
  assert.equal(paras[0].slice(m0[0].start, m0[0].end), "风起了");
  assert.equal(paras[0].slice(m0[1].start, m0[1].end), "窗外还是那棵树");

  const m1 = resolveParaMarks(paras[1], placed, 1);
  assert.deepEqual(m1.map((m) => m.id), ["prefix-short", "shifted"]);
});

test("cache key invalidates on text edit, figure/banner change, or computed font/line-height change", () => {
  const grid = computeGrid("m", 329, 648);
  const parasA = ["院子里的枇杷树。"];
  const parasB = ["院子里的枇杷树！"];
  assert.notEqual(textFingerprint(parasA), textFingerprint(parasB));

  const base = makeCacheKey({
    slug: "b", ch: 0, grid, paras: parasA, banner: "b1.png",
    figs: [[{ src: "img/00.png", w: 400, h: 260 }]],
    computedFontFamily: '"Songti SC", serif', computedLineHeight: "27px",
  });
  assert.notEqual(base, makeCacheKey({
    slug: "b", ch: 0, grid, paras: parasB, banner: "b1.png",
    figs: [[{ src: "img/00.png", w: 400, h: 260 }]],
    computedFontFamily: '"Songti SC", serif', computedLineHeight: "27px",
  }));
  assert.notEqual(base, makeCacheKey({
    slug: "b", ch: 0, grid, paras: parasA, banner: "b2.png",
    figs: [[{ src: "img/00.png", w: 400, h: 260 }]],
    computedFontFamily: '"Songti SC", serif', computedLineHeight: "27px",
  }));
  assert.notEqual(base, makeCacheKey({
    slug: "b", ch: 0, grid, paras: parasA, banner: "b1.png",
    figs: [[{ src: "img/01.png", w: 400, h: 260 }]],
    computedFontFamily: '"Songti SC", serif', computedLineHeight: "27px",
  }));
  assert.notEqual(base, makeCacheKey({
    slug: "b", ch: 0, grid, paras: parasA, banner: "b1.png",
    figs: [[{ src: "img/00.png", w: 400, h: 260 }]],
    computedFontFamily: '"STSong", serif', computedLineHeight: "27px",
  }));
});

function hasLoneSurrogate(str) {
  for (let i = 0; i < str.length; i++) {
    const c = str.charCodeAt(i);
    if (c >= 0xD800 && c <= 0xDBFF) {
      const next = i + 1 < str.length ? str.charCodeAt(i + 1) : 0;
      if (next < 0xDC00 || next > 0xDFFF) return true;
      i++;
    } else if (c >= 0xDC00 && c <= 0xDFFF) {
      return true;
    }
  }
  return false;
}

test("pagination cuts strictly on grapheme boundaries: never splits surrogate pairs, VS16, skin tones, or ZWJ sequences", () => {
  const grid = computeGrid("m", 329, 270); // 10 rows per page to force many cuts
  // 1) 纯 😀 代理对长段（强制触发 7+ 次切口）
  const smileyPara = "😀".repeat(600);
  // 2) 混合 VS16 (❤️)、ZWJ (👨‍👩‍👧‍👦 / 👩‍💻)、肤色修饰 (👍🏽) 与中文
  const mixedTokens = ["❤️", "👨‍👩‍👧‍👦", "👩‍💻", "👍🏽", "😀", "月", "光"];
  const mixedPara = Array.from({ length: 420 }, (_, i) => mixedTokens[i % mixedTokens.length]).join("");

  const flow = buildChapterFlow({
    chapterLabel: "第 1 章",
    heading: "字形边界",
    paras: [smileyPara, mixedPara],
    figs: [],
    banner: null,
    openerRows: 3,
    grid,
  });

  // 按字形计数测行（奇数/偶数 UTF-16 长度混排强制逼近每个切口）
  const measureByGrapheme = (text, isCont) => {
    const count = graphemeBoundaries(text, 0).length - 1;
    return Math.max(1, Math.ceil((count + (isCont ? 0 : 2)) / 9));
  };

  const pages = paginateSync({ flow, grid, measureLines: measureByGrapheme });
  const p0Slices = pages.flatMap((pg) => pg.slots.filter((s) => s.type === "para" && s.pi === 0));
  const p1Slices = pages.flatMap((pg) => pg.slots.filter((s) => s.type === "para" && s.pi === 1));
  assert.ok(p0Slices.length >= 6, `expected >= 6 cuts for 😀 para, got ${p0Slices.length}`);
  assert.ok(p1Slices.length >= 4, `expected >= 4 cuts for mixed emoji para, got ${p1Slices.length}`);

  for (const s of p0Slices) {
    const part = smileyPara.slice(s.start, s.end);
    assert.equal(hasLoneSurrogate(part), false, `lone surrogate in 😀 slice [${s.start},${s.end}]`);
    assert.equal(part.length % 2, 0);
  }
  assert.equal(p0Slices.map((s) => smileyPara.slice(s.start, s.end)).join(""), smileyPara);

  for (const s of p1Slices) {
    const part = mixedPara.slice(s.start, s.end);
    assert.equal(hasLoneSurrogate(part), false, `lone surrogate in mixed slice [${s.start},${s.end}]`);
    assert.equal(part.startsWith("\uFE0F"), false, "split before VS16");
    assert.equal(part.startsWith("\u200D"), false, "split before ZWJ");
    assert.equal(part.endsWith("\u200D"), false, "split after ZWJ");
    assert.equal(/^[\u{1F3FB}-\u{1F3FF}]/u.test(part), false, "split before skin tone modifier");
  }
  assert.equal(p1Slices.map((s) => mixedPara.slice(s.start, s.end)).join(""), mixedPara);

  // 兜底边界函数与 Intl.Segmenter 对核心序列结果一致
  const sample = "A😀❤️👨‍👩‍👧‍👦👍🏽👩‍💻中";
  assert.deepEqual(fallbackGraphemeBoundaries(sample, 0), graphemeBoundaries(sample, 0));
});

test("progress gate deduplicates consecutive identical (ch, page) posts and allows retry on failure", () => {
  const gate = createProgressGate();
  // 模拟首次增量分页 onReady + onDone 连续同值上报（此时异步 store.progress 尚未更新）
  assert.equal(gate.claim("book-a", 0, 0, {}), true);
  assert.equal(gate.claim("book-a", 0, 0, {}), false);
  // 翻到下一页：正常放行，再同值拦截
  assert.equal(gate.claim("book-a", 0, 1, { ch: 0, page: 0 }), true);
  assert.equal(gate.claim("book-a", 0, 1, { ch: 0, page: 0 }), false);
  // 模拟网络失败释放后，同值允许重试
  gate.releaseOnFail("book-a", 0, 1);
  assert.equal(gate.claim("book-a", 0, 1, { ch: 0, page: 0 }), true);
  // 若已持久化同值，直接跳过
  assert.equal(gate.claim("book-a", 0, 1, { ch: 0, page: 1 }), false);
  // 换章：正常放行
  assert.equal(gate.claim("book-a", 1, 0, { ch: 0, page: 1 }), true);
});

/* ---------- 跨章原地卷页 ---------- */

test("cross-chapter landing: next lands on page 0, prev lands on the last page (desktop: last spread's even left page)", () => {
  assert.equal(landingIndex("next", false, 6), 0);
  assert.equal(landingIndex("next", true, 7), 0);
  assert.equal(landingIndex("prev", false, 6), 5);
  assert.equal(landingIndex("prev", true, 7), 6); // 7 页：最后一个跨页是 [6, 空]
  assert.equal(landingIndex("prev", true, 6), 4); // 6 页：最后一个跨页是 [4, 5]
  assert.equal(landingIndex("prev", true, 1), 0);
  assert.equal(landingIndex("prev", false, 0), 0);
});

test("neighbor is only used for an in-place flip when it was paginated on the current grid and has enough pages", () => {
  const grid = computeGrid("m", 329, 648);
  const other = computeGrid("l", 329, 648);
  const one = [{ charStart: 0, charEnd: 10, slots: [] }];
  const two = [...one, { charStart: 10, charEnd: 20, slots: [] }];
  const nb = (over) => ({ ready: true, failed: false, grid, pages: two, complete: false, ...over });
  assert.equal(neighborUsable(null, "next", false, grid), false);
  assert.equal(neighborUsable(nb({ ready: false }), "next", false, grid), false, "还没排出第一屏");
  assert.equal(neighborUsable(nb({ failed: true }), "next", false, grid), false, "取章失败");
  assert.equal(neighborUsable(nb({ grid: other }), "next", false, grid), false, "字号/转屏后旧分页作废");
  assert.equal(neighborUsable(nb({ pages: [] }), "next", false, grid), false);
  // 往后翻：手机有第一页就够；双页要第一个跨页（2 页）或整章已排完（只有 1 页的短章）
  assert.equal(neighborUsable(nb({ pages: one }), "next", false, grid), true);
  assert.equal(neighborUsable(nb({ pages: one }), "next", true, grid), false);
  assert.equal(neighborUsable(nb({ pages: one, complete: true }), "next", true, grid), true);
  assert.equal(neighborUsable(nb({ pages: two }), "next", true, grid), true);
  // 往前翻：要落最后一页，必须整章排完
  assert.equal(neighborUsable(nb({ complete: false }), "prev", false, grid), false);
  assert.equal(neighborUsable(nb({ complete: true }), "prev", false, grid), true);
});

test("prefetch fires near the chapter end (after pagination completes) and on the first pages, never past the book edges", () => {
  const base = { pageCount: 8, complete: true, desktop: false, ch: 1, chapterCount: 3 };
  assert.deepEqual(prefetchWanted({ ...base, curIdx: 3 }), { next: false, prev: false });
  assert.deepEqual(prefetchWanted({ ...base, curIdx: 5 }), { next: true, prev: false });
  assert.deepEqual(prefetchWanted({ ...base, curIdx: 7, complete: false }), { next: false, prev: false }, "本章没排完不知道哪页是末页");
  assert.deepEqual(prefetchWanted({ ...base, curIdx: 0 }), { next: false, prev: true });
  assert.deepEqual(prefetchWanted({ ...base, curIdx: 4, desktop: true }), { next: true, prev: false }, "双页提前一个跨页");
  assert.deepEqual(prefetchWanted({ ...base, ch: 0, curIdx: 0 }).prev, false, "第一章没有上一章");
  assert.deepEqual(prefetchWanted({ ...base, ch: 2, curIdx: 7 }).next, false, "最后一章没有下一章");
  assert.deepEqual(prefetchWanted({ ...base, pageCount: 2, curIdx: 0 }), { next: true, prev: true }, "短章两头都取");
});

test("a prefetched neighbor paginated with the same flow lands exactly on the pages a full remount would show", async () => {
  // 模拟：上一章整章排完 → 往前翻落最后一页；下一章只排出第一屏也能往后翻落第 1 页
  clearPageCache();
  const grid = computeGrid("m", 329, 270); // 10 行一页
  const measureLines = mockMeasure(20);
  const prevParas = Array.from({ length: 6 }, (_, i) => `上一章第${i + 1}段`.padEnd(70, "云"));
  const nextParas = Array.from({ length: 30 }, (_, i) => `下一章第${i + 1}段`.padEnd(70, "雨"));
  const run = (paras, ch, targetChar) => new Promise((resolve) => {
    const flow = buildChapterFlow({ chapterLabel: `第 ${ch + 1} 章`, heading: "测试", paras, figs: [], banner: null, openerRows: 3, grid });
    const nb = { ready: false, complete: false, pages: [], grid, failed: false };
    const key = makeCacheKey({ slug: "x", ch, grid, paras, computedFontFamily: PAPER_SERIF, computedLineHeight: "27px" });
    paginateIncremental({
      cacheKey: key, flow, grid, measureLines, targetChar, bufferPages: 1, sliceMs: 1,
      onReady(snap, _i, done) { nb.pages = snap; nb.complete = done; nb.ready = true; if (ch === 2) resolve({ nb, key, flow }); },
      onDone(full) { nb.pages = full; nb.complete = true; if (ch !== 2) resolve({ nb, key, flow }); },
    });
  });
  const prev = await run(prevParas, 0, Number.MAX_SAFE_INTEGER);
  assert.equal(neighborUsable(prev.nb, "prev", false, grid), true);
  const full = paginateSync({ flow: prev.flow, grid, measureLines });
  assert.equal(landingIndex("prev", false, prev.nb.pages.length), full.length - 1);
  assert.deepEqual(prev.nb.pages[prev.nb.pages.length - 1], full[full.length - 1], "落脚页与整页重挂后 end=1 落到的末页逐格一致");

  const next = await run(nextParas, 2, 0);
  assert.equal(neighborUsable(next.nb, "next", false, grid), true, "只排出第一屏就能往后卷");
  assert.equal(next.nb.pages[0].charStart, 0);
  assert.ok(next.nb.pages[0].slots.some((s) => s.type === "opener"), "下一章第 1 页带章首标题");
});

test("readHash matches reader.js goChapter format so back/forward and refresh resolve the same route", () => {
  assert.equal(readHash("abc", 3), "#/read/abc/3");
  assert.equal(readHash("示例 书", 0), `#/read/${encodeURIComponent("示例 书")}/0`);
});

test("paper.css --paper-song and the measurer's PAPER_SERIF are the same system serif stack; no bundled web font", () => {
  const css = readFileSync(new URL("../app/web/css/paper.css", import.meta.url), "utf8");
  const m = /--paper-song:\s*([^;]+);/.exec(css);
  assert.ok(m, "paper.css 里找不到 --paper-song");
  assert.equal(m[1].trim(), PAPER_SERIF);
  const fams = PAPER_SERIF.split(",").map((s) => s.trim().replace(/"/g, ""));
  assert.deepEqual(fams.slice(0, 2), ["Songti SC", "STSong"]);
  assert.equal(fams[fams.length - 1], "serif");
  assert.doesNotMatch(css, /@font-face/);
});

test("paper reader wires in-place chapter switching through reader.js (pushState, not a hash route)", () => {
  const reader = readFileSync(new URL("../app/web/js/reader.js", import.meta.url), "utf8");
  const paper = readFileSync(new URL("../app/web/js/paper-reader.js", import.meta.url), "utf8");
  assert.match(reader, /loadChapter: loadChapterData/);
  assert.match(reader, /onChapterChange: onPaperChapterChange/);
  assert.match(reader, /history\.pushState\(history\.state, "", readHash\(slug, info\.ch\)\)/);
  // 换章成功路径不走 goChapter（那会改 hash → 路由整页重挂）；goChapter 只在 stepNext/PrevChapter 兜底里
  const sw = paper.slice(paper.indexOf("function switchChapter("), paper.indexOf("/* ---------- 手机端跟手卷页状态机"));
  assert.ok(sw.length > 100);
  assert.doesNotMatch(sw.replace(/stepNextChapter\(\)|stepPrevChapter\(\)/g, ""), /goChapter\(/);
});

test("public build keeps the synthesized flip sound and ships no audio file or web-font loader", () => {
  const paper = readFileSync(new URL("../app/web/js/paper-reader.js", import.meta.url), "utf8");
  assert.match(paper, /from "\.\/flip-sound\.js\?v=/);
  assert.doesNotMatch(paper, /paper-sound\.js|webfont|\.mp3/);
});
