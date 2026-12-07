// 纸书跨章原地卷页的「相邻章」：提前取好上一章 / 下一章的正文，并按当前行格排好分页，
// 到章界时阅读器直接拿来卷页，不再改 hash 整页重挂。取不到、排不完、行格变了就当没有，阅读器退回整页跳转。
//
// 一份 nb（neighbor）长这样：
//   { dir: "next"|"prev", ch, grid, pages, complete, ready, failed, dead,
//     paras, figs, media, mediaP, heading, chapLabel, headR, marks, paginator, measurer }
import {
  buildChapterFlow,
  createDomMeasurer,
  makeCacheKey,
  neighborUsable,
  paginateIncremental,
} from "./paper-paginate.js?v=v1";

/**
 * @param {object} o
 * @param {string} o.slug
 * @param {number} o.chapterCount
 * @param {(ch:number) => Promise<object>} o.loadChapter  reader.js 给的取章（正文 + 插图清单 + 媒体）
 * @param {(heading:string, label:string) => string} o.headRightOf  右眉题怎么取（与当前章同一口径）
 * @param {() => boolean} o.isAlive  阅读器还活着（没销毁、没降级）
 */
export function createNeighborStore({ slug, chapterCount, loadChapter, headRightOf, isAlive }) {
  const slots = { next: null, prev: null };
  const dataCache = new Map(); // ch → Promise<正文数据>；取失败的会被删掉，下次再试

  function remember(ch, data) {
    dataCache.set(ch, Promise.resolve(data));
  }

  function getChapterData(ch) {
    if (!dataCache.has(ch)) {
      const p = Promise.resolve().then(() => loadChapter(ch));
      p.catch(() => dataCache.delete(ch));
      dataCache.set(ch, p);
    }
    return dataCache.get(ch);
  }

  function dispose(nb) {
    if (!nb) return;
    nb.dead = true;
    if (nb.paginator) { nb.paginator.cancel(); nb.paginator = null; }
    if (nb.measurer) { nb.measurer.dispose(); nb.measurer = null; }
  }

  /** 行格要重算 / 换章 / 销毁时：两边都作废 */
  function drop() {
    dispose(slots.next); slots.next = null;
    dispose(slots.prev); slots.prev = null;
  }

  const alive = (nb) => isAlive() && !nb.dead && slots[nb.dir] === nb;

  function paginate(nb, grid) {
    nb.measurer = createDomMeasurer(grid);
    const openerRows = nb.measurer.measureOpenerRows(nb.chapLabel, nb.heading);
    const banner = nb.media && nb.media.banner ? nb.media.banner : null;
    const flow = buildChapterFlow({
      chapterLabel: nb.chapLabel, heading: nb.heading, paras: nb.paras, figs: nb.figs,
      banner, openerRows, grid,
    });
    // 与阅读器本章分页同一把缓存键：换过去以后本章重排能直接命中
    const cacheKey = makeCacheKey({
      slug, ch: nb.ch, grid, paras: nb.paras, banner, figs: nb.figs,
      computedFontFamily: nb.measurer.computedFontFamily,
      computedLineHeight: nb.measurer.computedLineHeight,
    });
    nb.paginator = paginateIncremental({
      cacheKey, flow, grid,
      measureLines: nb.measurer.measureLines,
      targetChar: nb.dir === "prev" ? Number.MAX_SAFE_INTEGER : 0, // 往前翻要末页：整章排完才 ready
      bufferPages: 1,
      sliceMs: 8,
      onReady(snap, _idx, isDone) {
        if (!alive(nb)) return;
        nb.pages = snap; nb.complete = isDone; nb.ready = true;
      },
      onProgress(snap) {
        if (alive(nb)) nb.pages = snap;
      },
      onDone(full) {
        if (nb.measurer) { nb.measurer.dispose(); nb.measurer = null; }
        nb.paginator = null;
        if (!alive(nb)) return;
        nb.pages = full; nb.complete = true; nb.ready = true;
      },
    });
  }

  /** 确保 dir 方向（相对当前章 ch）有一份按 grid 排的相邻章在取/排；已有就不动 */
  function ensure(dir, ch, grid) {
    if (typeof loadChapter !== "function" || !grid) return null;
    const target = dir === "next" ? ch + 1 : ch - 1;
    if (target < 0 || target >= chapterCount) return null;
    const have = slots[dir];
    if (have && have.ch === target && have.grid === grid && !have.failed) return have;
    dispose(have);
    const nb = { dir, ch: target, grid, pages: [], complete: false, ready: false, failed: false, dead: false, paginator: null, measurer: null, marks: null };
    slots[dir] = nb;
    getChapterData(target).then((data) => {
      if (!alive(nb)) return;
      Object.assign(nb, {
        paras: data.paras, figs: data.figs, media: data.media || null, mediaP: data.mediaP,
        heading: data.heading, chapLabel: data.chapLabel, headR: headRightOf(data.heading, data.chapLabel),
      });
      try { paginate(nb, grid); } catch (err) {
        nb.failed = true;
        console.warn(`[纸书模式] 第 ${target + 1} 章预分页失败，到章界时退回整页跳转：`, err);
      }
    }).catch((err) => {
      nb.failed = true;
      console.warn(`[纸书模式] 第 ${target + 1} 章预取失败，到章界时退回整页跳转：`, err && err.message ? err.message : err);
    });
    return nb;
  }

  /** 现在就能原地卷进去的相邻章；不能就返回 null（调用方退回整页跳转） */
  function ready(dir, desktop, grid) {
    const nb = slots[dir];
    return neighborUsable(nb, dir, desktop, grid) ? nb : null;
  }

  /** nb 还是不是当前那份（卷页途中可能因转屏/改字号作废） */
  function isCurrent(nb) {
    return !!nb && !nb.dead && slots[nb.dir] === nb;
  }

  /** 换章：把 nb 从槽里接走（停掉它的后台分页），另一边作废 */
  function adopt(nb) {
    slots[nb.dir] = null;
    drop();
    if (nb.paginator) { nb.paginator.cancel(); nb.paginator = null; }
    if (nb.measurer) { nb.measurer.dispose(); nb.measurer = null; }
    return nb;
  }

  return { remember, ensure, ready, isCurrent, adopt, drop };
}
