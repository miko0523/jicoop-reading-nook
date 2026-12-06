// 页面级数据：书 / 进度 / 状态 / 每本书的批注，以及从它们推出来的"书的样子"
import { api } from "./api.js?v=v1";
import { unreadOf, bookmarkActors, refreshUnread, hasNewChapter, lastOpenedLocal } from "./unread.js?v=v1";
import { authorActor } from "./people.js?v=v1";

export const store = {
  books: [], progress: {}, library: {}, topics: [],
  annos: {}, // slug → [{ch, annos}]
  loadedAt: 0,
};

let loadingShelf;
const loadingAnnos = new Map();
const completeAnnoBooks = new Set();

/** 书架只读取基础书目、阅读状态、选题和未读汇总。 */
export async function loadAll(force = false) {
  if (loadingShelf) return loadingShelf;
  if (!force && store.loadedAt && Date.now() - store.loadedAt < 15000) return store;
  loadingShelf = Promise.all([
    api.books(), api.progress().catch(() => ({})), api.library().catch(() => ({})), api.topics().catch(() => []),
    refreshUnread(),
  ]).then(([books, progress, library, topics]) => {
    Object.assign(store, { books, progress, library, topics, loadedAt: Date.now() });
    return store;
  }).finally(() => { loadingShelf = null; });
  return loadingShelf;
}

export async function findBook(slug) {
  if (!store.loadedAt) await loadAll();
  let book = store.books.find((b) => b.slug === slug);
  if (!book) { await loadAll(true); book = store.books.find((b) => b.slug === slug); }
  return book || null;
}

export function loadBookAnnotations(book, force = false) {
  const { slug } = book;
  if (loadingAnnos.has(slug)) return loadingAnnos.get(slug);
  if (!force && completeAnnoBooks.has(slug)) return Promise.resolve(true);
  const loading = Promise.all([api.bookAnnotations(book), refreshUnread(slug)])
    .then(([annos]) => {
      store.annos[slug] = annos;
      completeAnnoBooks.add(slug);
      return true;
    })
    .catch((error) => {
      console.warn(`[annotations] ${slug} 暂时读不到：`, error?.message || error);
      return false;
    })
    .finally(() => { loadingAnnos.delete(slug); });
  loadingAnnos.set(slug, loading);
  return loading;
}

export async function reloadChapterAnnos(slug, ch) {
  await loadingAnnos.get(slug);
  const annos = await api.annotations(slug, ch).catch(() => []);
  const list = store.annos[slug] || (store.annos[slug] = []);
  list[ch] = { ch, annos: Array.isArray(annos) ? annos : [] };
  return list[ch].annos;
}

/** [{anno, ch}] 摊平一本书的批注，可按 kind 过滤 */
export function bookEntries(slug, kind = null) {
  const out = [];
  for (const chapter of store.annos[slug] || []) {
    if (!chapter) continue;
    const { ch, annos } = chapter;
    for (const anno of annos) {
      if (kind && annoKind(anno) !== kind) continue;
      out.push({ anno, ch });
    }
  }
  return out;
}

// 历史条目没有 kind，按 note 是否为空推（与服务端口径一致）
export function annoKind(anno) {
  if (anno.kind === "highlight" || anno.kind === "thought") return anno.kind;
  return String(anno.note || "").trim() ? "thought" : "highlight";
}

export function bookUnread(slug, kind = null) {
  return unreadOf(slug, bookEntries(slug, kind));
}

/** 书签：最近点名/回复主人的成员，最多 3 根。后端 bookmark_actors 优先；降级时按未读回复推 */
export function ribbonsOf(slug) {
  const fromApi = bookmarkActors(slug);
  if (fromApi) return fromApi;
  const actors = [];
  for (const u of bookUnread(slug)) {
    if (!actors.includes(u.reply.actor)) actors.push(u.reply.actor);
    if (actors.length === 3) break;
  }
  return actors;
}

export function isOurs(book) { return !!book.author; }

export function bookStatus(book) {
  const lib = store.library[book.slug];
  if (lib === "finished") return "finished";
  if (lib === "reading" || store.progress[book.slug]) return "reading";
  return "unread";
}

/** 连载/完结：写作选题里同名认领 completed → 完结；我们写的其它书 → 连载；导入的书不标 */
export function serialTag(book) {
  if (!isOurs(book)) return null;
  const actor = authorActor(book);
  for (const topic of store.topics) {
    const claim = actor && topic.claims && topic.claims[actor];
    if (claim && claim.title === book.title && claim.status === "completed") return "完结";
  }
  return "连载";
}

// 后端进度拆成两份——furthest 只往前（书架、「读过 / 读到这里」看它），
// resume 是最后停的地方（「继续阅读」和打开章节时回到的位置看它）；老数据两份都等于顶层 ch/page
// seen = 打开过的章号（目录里「读过」只认它，跳章不会把中间没打开的章也算读过）；
// 后端没给 seen（旧版本、老记录）就按旧口径兜底成 0..furthest.ch 全部
export function seenChapters(raw) {
  if (raw && Array.isArray(raw.seen)) return raw.seen.filter((i) => Number.isInteger(i) && i >= 0);
  const p = raw && (raw.furthest || raw);
  const last = p && Number.isInteger(p.ch) ? Math.min(p.ch, 4999) : -1;
  return Array.from({ length: last + 1 }, (_, i) => i);
}

export function progressOf(book) {
  const raw = store.progress[book.slug];
  const p = raw && (raw.furthest || raw);
  const total = book.chapters.length;
  if (!p || !(p.ch < total)) return { ch: 0, total, ratio: 0, started: false, seen: [] };
  return { ch: p.ch, total, ratio: Math.min(1, (p.ch + 1) / total), started: true, seen: seenChapters(raw) };
}

export function resumeOf(book) {
  const raw = store.progress[book.slug];
  const p = raw && (raw.resume || raw);
  return p && p.ch < book.chapters.length ? p.ch : null;
}

export function newChapterDot(book) {
  return isOurs(book) && hasNewChapter(book.slug, book.chapters.length);
}

/* ---------- 每章日期（12/3 主人：目录里看不到哪天的；又拍「讲于xxx可以」） ----------
 * 只读后端 /api/books 的两份合同，都与章节等长、每格是台北日期 "YYYY-MM-DD" 或 null：
 *   chapter_told_dates —— 哪天第一次读给主人听的（可选，由部署方自己的工具写进 meta）
 *   chapter_dates      —— 哪天上架的
 * 有首讲日就显示「讲于 M/D」，没有才回退「上架于 M/D」；两份都没有就不显示。
 * 后端已经按真实证据换算好日子，前端不转时区、不猜、不把两种日期混成一种。 */
const YEAR_FMT = new Intl.DateTimeFormat("en", { timeZone: "Asia/Taipei", year: "numeric" });

function dayText(raw, now) {
  const m = typeof raw === "string" ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw) : null;
  if (!m) return "";
  const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (month < 1 || month > 12 || day < 1 || day > days[month - 1]) return "";
  return year === Number(YEAR_FMT.format(now)) ? `${month}/${day}` : `${year}/${month}/${day}`;
}

function slotOf(book, field, i) {
  return book && Array.isArray(book[field]) ? book[field][i] : null;
}

/** 上架日："11/22"；不是今年的带年份 "2025/11/22"；没有就返回 "" */
export function chapterDay(book, i, now = new Date()) {
  return dayText(slotOf(book, "chapter_dates", i), now);
}

/** 目录里那枚小灰字：「讲于 8/17」优先，回退「上架于 11/22」，都没有返回 "" */
export function chapterDateLabel(book, i, now = new Date()) {
  const told = dayText(slotOf(book, "chapter_told_dates", i), now);
  if (told) return `讲于 ${told}`;
  const shelved = chapterDay(book, i, now);
  return shelved ? `上架于 ${shelved}` : "";
}

export function counts(slug) {
  const entries = bookEntries(slug);
  return {
    highlight: entries.filter((e) => annoKind(e.anno) === "highlight").length,
    thought: entries.filter((e) => annoKind(e.anno) === "thought").length,
    unread: bookUnread(slug).length,
  };
}

/** 最近一次读的时间（毫秒）：后端 /api/progress 每本带 ts（秒，写进度时更新）→ 优先；
 *  没有进度记录的（只标了"正在看"没翻过）用本机记的最近打开时间兜底；都没有 = 0 */
export function lastReadAt(book) {
  const p = store.progress[book.slug];
  if (p && Number(p.ts) > 0) return Number(p.ts) * 1000;
  return lastOpenedLocal(book.slug);
}
