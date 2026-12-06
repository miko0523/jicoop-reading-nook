// 共用批注坐标解析器（默认阅读页与纸书阅读页唯一口径，纯函数可无 DOM 单测）：
// 严格保留现役 placeAnnos/deco 对「同句重复 (p,o)、锚点前缀重叠、章节修订后换段、anchor_gone」的全部语义。
import { PEOPLE } from "./people.js?v=v1";

function isThoughtAnno(anno) {
  if (anno.kind === "highlight" || anno.kind === "thought") return anno.kind === "thought";
  return !!String(anno.note || "").trim();
}

function countIn(para, s) {
  let n = 0;
  for (let j = para.indexOf(s); j >= 0; j = para.indexOf(s, j + s.length)) n++;
  return n;
}

/**
 * 章节改过之后——原句没了（anchor_gone）的不画，只在面板里标「原句已改」；
 * 原句还在但段落挪了位，(p, o) 对不上就按原文找第一处，不让划线悄悄消失。
 */
export function placeAnnos(annos, paras) {
  const out = [];
  for (const a of (annos || [])) {
    if (!a || !a.anchor || a.anchor_gone) continue;
    if (!Number.isInteger(a.p) || countIn(paras[a.p] || "", a.anchor) > (a.o || 0)) { out.push(a); continue; }
    const pi = paras.findIndex((p) => p.includes(a.anchor));
    if (pi >= 0) out.push({ ...a, p: pi, o: 0 });
  }
  return out;
}

/**
 * 解析一段内所有命中的批注精确区间（与原 deco() 扫描顺序、重词计数、前缀重叠优先级逐字一致）。
 * 返回按位置递增、互不重叠的 [{ anno, id, start, end, who, color, writers }]。
 */
export function resolveParaMarks(para, annos, pi) {
  const marks = [];
  if (!para || !annos || !annos.length) return marks;
  let pos = 0;
  const counters = {};
  const hitAt = (a, ord) => a.p === undefined || a.p === null || (a.p === pi && ord === a.o);
  for (;;) {
    let best = null, bi = -1, hit = false;
    for (const a of annos) {
      if (!a.anchor) continue;
      const j = para.indexOf(a.anchor, pos);
      if (j < 0) continue;
      const h = hitAt(a, counters[a.id] || 0);
      // 同一位置多条锚点重叠（一条是另一条的前缀）时，优先坐标命中的那条
      if (bi < 0 || j < bi || (j === bi && h && !hit)) { best = a; bi = j; hit = h; }
    }
    if (!best) break;
    counters[best.id] = (counters[best.id] || 0) + 1;
    const end = bi + best.anchor.length;
    if (hit) {
      const who = best.who || "user";
      const color = (PEOPLE[who] || PEOPLE.user).color;
      const writers = [];
      if (isThoughtAnno(best)) writers.push("user");
      for (const r of (best.replies || [])) {
        if (r.actor && !writers.includes(r.actor)) writers.push(r.actor);
      }
      marks.push({ anno: best, id: best.id, start: bi, end, who, color, writers });
    }
    pos = end;
  }
  return marks;
}

/** 把整段批注区间裁剪到某个跨页片段 [sliceStart, sliceEnd]，句尾标记仅落真句尾 isTail=true 的那页 */
export function sliceMarks(marks, sliceStart, sliceEnd) {
  if (!marks || !marks.length || sliceEnd <= sliceStart) return [];
  const out = [];
  for (const m of marks) {
    const s = Math.max(m.start, sliceStart);
    const e = Math.min(m.end, sliceEnd);
    if (e <= s) continue;
    out.push({
      ...m,
      localStart: s - sliceStart,
      localEnd: e - sliceStart,
      isHead: m.start >= sliceStart && m.start < sliceEnd,
      isTail: m.end > sliceStart && m.end <= sliceEnd,
    });
  }
  return out;
}
