// 可选封面图（9/28 主人第二条反馈）：有图用图，没图退回布面（视觉第二版起）。
// 封面底图来自 covers/<slug>/cover.png（书架封面墙、续读卡缩略图、书详情信息卡底图共用这一次探测）。
// 书名/作者/进度/书签/标签仍由页面叠加，图里不烧字（9/27 16:10 封面管线定型）。
//
// 视觉第二版：探测结果记在本机（localStorage 一个键一张表），再进书架直接按记录画对的版式，不再出现版式切换。
//   - 表的键是封面图完整地址（地址里含 slug；以后地址若带 ?v= 版本或更新时间，换了封面自然换键、旧记录失效）；
//   - 值只认 1（有图）/ 0（明确没有：图片加载失败且同地址回 404/410）；网络错误、其它状态码一律不记，下次再探；
//   - 读坏了（不是 JSON、不是对象、值不是 0/1）当空表；写入包 try/catch（隐私模式、配额满都不影响页面）；最多留 400 条，旧的先丢。
// 记录只决定「先画成什么样」，每次打开页面仍照旧探测一遍（同一张图走浏览器缓存，行为与以前一样），结果再回写记录。
import { assetURL } from "./runtime.js?v=v1";

const KEY = "nook_v2_covers";
const MAX_RECORDS = 400;
const resolved = new Map(); // slug → 本次打开页面已探测到的结果 {cover, known:true}
const pending = new Map();
let book = null; // 记录表的内存副本（首次用到时从 localStorage 读一次）

export function coverURL(slug) {
  return assetURL(`covers/${encodeURIComponent(slug)}/cover.png`);
}

function readBook() {
  if (book) return book;
  book = {};
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "{}");
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      for (const [k, v] of Object.entries(raw)) if (v === 0 || v === 1) book[k] = v;
    }
  } catch (e) { /* 读坏了：当空表 */ }
  return book;
}

function remember(url, has) {
  const map = readBook();
  delete map[url]; // 重新插到末尾，超量时先丢最久没更新的
  map[url] = has ? 1 : 0;
  const keys = Object.keys(map);
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_RECORDS))) delete map[k];
  try { localStorage.setItem(KEY, JSON.stringify(map)); } catch (e) { /* 配额满 / 隐私模式：只在本次生效 */ }
}

/** 本机记录：1 有图 / 0 明确没有 / null 没记过 */
export function coverRecord(slug) {
  const v = readBook()[coverURL(slug)];
  return v === 0 || v === 1 ? v : null;
}

/** "ok" 有图；"none" 明确没有（404/410）；"unknown" 说不准（网络错误、其它状态、图坏了），不记 */
function probe(url) {
  return new Promise((res) => {
    const img = new Image();
    img.fetchPriority = "low";
    img.onload = () => res("ok");
    img.onerror = () => {
      // <img> 分不清「没有这张图」和「网断了」：只在失败时再问一次状态码
      fetch(url, { credentials: "same-origin", cache: "no-store" })
        .then((r) => res(r.status === 404 || r.status === 410 ? "none" : "unknown"))
        .catch(() => res("unknown"));
    };
    img.src = url;
  });
}

/** 探测一本书的封面（本次打开页面内只探一次；说不准的不缓存，下次调用再探）→ {cover, known} */
export function coverOf(slug) {
  if (resolved.has(slug)) return Promise.resolve(resolved.get(slug));
  if (pending.has(slug)) return pending.get(slug);
  const url = coverURL(slug);
  const p = probe(url).then((result) => {
    pending.delete(slug);
    if (result === "unknown") return { cover: null, known: false };
    const art = { cover: result === "ok" ? url : null, known: true };
    resolved.set(slug, art);
    remember(url, result === "ok");
    return art;
  });
  pending.set(slug, p);
  return p;
}

/** 本次已探测过 → 用探测结果；否则用本机记录；都没有 → known=false（书架先按布面画，探到图再淡入） */
export function coverSync(slug) {
  if (resolved.has(slug)) return resolved.get(slug);
  const rec = coverRecord(slug);
  if (rec === 1) return { cover: coverURL(slug), known: true };
  if (rec === 0) return { cover: null, known: true };
  return { cover: null, known: false };
}

/** 本次打开页面里是否已经探测过（书架据此决定还要不要补探） */
export function coverProbed(slug) {
  return resolved.has(slug);
}
