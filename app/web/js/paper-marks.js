// 纸书页面里的划线（柔和彩铅半截笔）与句尾彩铅小斜撇的 HTML（12/6 从 paper-reader.js 按职责拆出，逻辑未改）。
// 跨页划线按页切片：只有真正的尾片才画小斜撇。
import { sliceMarks } from "./anno-locate.js?v=v2";
import { esc, PEOPLE } from "./people.js?v=v2";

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

export function renderSlicedPara(paraText, marks, start, end) {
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
