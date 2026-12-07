// 「未读」判断收在这一个文件里。
// 已读状态走后端：
//   GET  /api/reader/unread[?book=<slug>]  → {books:[{book,count,bookmark_actors,items:[{annotation_id,chapter,actor,at}]}]}
//   POST /api/reader/seen {book, items:[{annotation_id, actor}]} → {ok, marked}（幂等；400 = 条目不存在，不重试）
// localStorage 只在接口不可达时降级用，并把 source 标成 "local"，UI 上不假装已同步。
import { apiFetch } from "./runtime.js?v=v2";
// 新章小圆点 / 最近打开时间没有后端，仍是本机记录。
const SEEN_KEY = "nook_v2_seen";        // 降级用：已看过的回复 key
const CHAPTERS_KEY = "nook_v2_chapters"; // 每本书上次看到的章节数（新章小圆点）
const OPENED_KEY = "nook_v2_opened";     // 最近打开时间（本机兜底，后端 progress.ts 才是主口径）

export const state = {
  source: "api",   // "api" | "local"（接口不可达时）
  books: {},       // slug → {count, bookmark_actors, items:[{annotation_id, chapter, actor, at}]}
  lastError: null, // 最近一次 seen 失败的原因（面板上明示）
};

function readJSON(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key) || "") ?? fallback; } catch (e) { return fallback; }
}
function writeJSON(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 隐私模式等：忽略 */ }
}

export function replyKey(anno, reply) {
  return `${anno.id}|${reply.actor}|${reply.ts}`;
}

/** 从后端拉未读（全站或单本）。失败 → 降级到本机口径 */
export async function refreshUnread(slug = null) {
  const url = `reader/unread${slug ? `?book=${encodeURIComponent(slug)}` : ""}`;
  try {
    const r = await apiFetch(url);
    if (!r.ok) throw new Error(`${r.status}`);
    const data = await r.json();
    if (!slug) state.books = {};
    else delete state.books[slug];
    for (const b of data.books || []) state.books[b.book] = b;
    state.source = "api";
  } catch (e) {
    state.source = "local";
    console.warn("[unread] /api/reader/unread 不可达，降级为本机口径:", e.message);
  }
  return state;
}

function localUnread(entries) {
  const seen = new Set(readJSON(SEEN_KEY, []));
  const out = [];
  for (const { anno, ch } of entries) {
    for (const reply of anno.replies || []) {
      if (!reply.actor || seen.has(replyKey(anno, reply))) continue;
      out.push({ anno, ch, reply, key: replyKey(anno, reply), slug: null });
    }
  }
  return out;
}

/** entries: [{anno, ch}]（一本书的批注）→ 未读回复列表，最新在前 */
export function unreadOf(slug, entries) {
  if (state.source === "local") return localUnread(entries).sort((a, b) => String(b.reply.ts).localeCompare(String(a.reply.ts)));
  const items = (state.books[slug] || { items: [] }).items;
  const out = [];
  for (const it of items) {
    const entry = entries.find((e) => e.anno.id === it.annotation_id);
    if (!entry) continue;
    const reply = (entry.anno.replies || []).find((r) => r.actor === it.actor) || { actor: it.actor, text: "", ts: it.at };
    out.push({ anno: entry.anno, ch: entry.ch, reply, key: `${it.annotation_id}|${it.actor}`, slug, at: it.at });
  }
  out.sort((a, b) => String(b.at || b.reply.ts).localeCompare(String(a.at || a.reply.ts)));
  return out;
}

/** 书签用的人：后端算好的 bookmark_actors（最多 3、最近在前）；降级时由调用方按未读回复推 */
export function bookmarkActors(slug) {
  if (state.source === "local") return null;
  return (state.books[slug] || { bookmark_actors: [] }).bookmark_actors.slice(0, 3);
}

/** 在面板里展示出来即算已读：POST /api/reader/seen。返回 true=已同步；失败不吞、不重试 */
export async function markSeen(slug, unreadList) {
  if (!unreadList.length) return true;
  if (state.source === "local") {
    const set = new Set(readJSON(SEEN_KEY, []));
    unreadList.forEach((u) => set.add(u.key));
    writeJSON(SEEN_KEY, [...set].slice(-2000));
    state.lastError = "接口不可达，只记在本机";
    return false;
  }
  const items = unreadList.map((u) => ({ annotation_id: u.anno.id, actor: u.reply.actor }));
  try {
    const r = await apiFetch("reader/seen", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ book: slug, items }),
    });
    if (!r.ok) {
      const body = await r.text().catch(() => "");
      state.lastError = `已读没同步到服务器（${r.status}）`;
      console.error("[unread] POST /api/reader/seen 失败，不重试:", r.status, body.slice(0, 200));
      return false;
    }
    state.lastError = null;
    const b = state.books[slug];
    if (b) {
      const gone = new Set(items.map((i) => `${i.annotation_id}|${i.actor}`));
      b.items = b.items.filter((i) => !gone.has(`${i.annotation_id}|${i.actor}`));
      b.count = b.items.length;
      b.bookmark_actors = [...new Set(b.items.map((i) => i.actor))].slice(0, 3);
    }
    return true;
  } catch (e) {
    state.lastError = `已读没同步到服务器（${e.message}）`;
    console.error("[unread] POST /api/reader/seen 网络失败，不重试:", e);
    return false;
  }
}

// ---- 以下没有后端，仍是本机记录 ----
export function hasNewChapter(slug, chapterCount) {
  const map = readJSON(CHAPTERS_KEY, {});
  return slug in map && chapterCount > map[slug];
}
/** 上次打开书页时记下的章数（没记过返回 null）：书详情据此在目录里给新章标胶囊，要在 markChaptersSeen 之前读 */
export function seenChapterCount(slug) {
  const map = readJSON(CHAPTERS_KEY, {});
  return slug in map ? Number(map[slug]) : null;
}
export function markChaptersSeen(slug, chapterCount) {
  const map = readJSON(CHAPTERS_KEY, {}); map[slug] = chapterCount; writeJSON(CHAPTERS_KEY, map);
}
export function lastOpenedLocal(slug) {
  return Number(readJSON(OPENED_KEY, {})[slug]) || 0;
}
export function markOpened(slug) {
  const map = readJSON(OPENED_KEY, {}); map[slug] = Date.now(); writeJSON(OPENED_KEY, map);
}
