// 生成文件，勿手改：node tools/build_web.mjs（v2）

// app/web/js/runtime.js?v=v2
var readerMount = location.pathname.startsWith("/reader/");
var APP_BASE = readerMount ? "/reader" : "/v2";
var API_BASE = readerMount ? `${APP_BASE}/api` : "/api";
function assetURL(path) {
  return `${APP_BASE}/${String(path).replace(/^\/+/, "")}`;
}
function apiURL(path) {
  return `${API_BASE}/${String(path).replace(/^\/+/, "")}`;
}
var CSRF = { cookie: "", header: "" };
var COOKIE_NAME_RE = /^[A-Za-z0-9_-]{1,64}$/;
var HEADER_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9-]{0,63}$/;
function configureAuth(auth) {
  const cookie = auth && typeof auth.csrf_cookie === "string" ? auth.csrf_cookie : "";
  const header = auth && typeof auth.csrf_header === "string" ? auth.csrf_header : "";
  const ok = COOKIE_NAME_RE.test(cookie) && HEADER_NAME_RE.test(header);
  CSRF.cookie = ok ? cookie : "";
  CSRF.header = ok ? header : "";
}
function csrfToken() {
  if (!CSRF.cookie || typeof document === "undefined") return "";
  const prefix = `${CSRF.cookie}=`;
  const entry = document.cookie.split(";").map((item) => item.trim()).find((item) => item.startsWith(prefix));
  return entry ? decodeURIComponent(entry.slice(prefix.length)) : "";
}
function apiFetch(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  if (CSRF.header && !["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = csrfToken();
    if (csrf) headers.set(CSRF.header, csrf);
  }
  return fetch(apiURL(path), { ...options, method, headers, credentials: "same-origin" });
}

// app/web/js/api.js?v=v2
var JSON_HEADERS = { "Content-Type": "application/json" };
async function get(path) {
  const r = await apiFetch(path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}
async function post(path, body) {
  const r = await apiFetch(path, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
  let data = null;
  try {
    data = await r.json();
  } catch (e) {
    data = null;
  }
  if (!r.ok) throw Object.assign(new Error(data && data.error || `${r.status}`), { status: r.status, data });
  return data;
}
var enc = encodeURIComponent;
var lastSaveNote = "";
function saveNote(msg, needLogin) {
  let el = document.querySelector(".save-note");
  if (!el) {
    el = document.createElement("div");
    el.className = "save-note";
    document.body.appendChild(el);
  }
  el.innerHTML = `<span></span>${needLogin ? `<a href="${APP_BASE}/">重新登录</a>` : ""}<button type="button" aria-label="关掉">×</button>`;
  el.querySelector("span").textContent = msg;
  el.querySelector("button").onclick = () => el.remove();
}
async function save(path, body) {
  try {
    const data = await post(path, body);
    if (lastSaveNote) {
      lastSaveNote = "";
      document.querySelector(".save-note")?.remove();
    }
    return data || {};
  } catch (err) {
    const s = err && err.status;
    const msg = s === 401 ? "主人身份未确认，进度没存上" : s === 403 ? "没有保存权限，进度没存上" : s ? `进度没存上（${s}）` : "网络断了，进度没存上";
    if (msg !== lastSaveNote) {
      lastSaveNote = msg;
      saveNote(msg, s === 401);
    }
    return null;
  }
}
var api = {
  /** 成员表（公开字段）：{owner:{name,short,color}, agents:[{id,name,short,color}]} */
  members: () => get("members"),
  books: () => get("books"),
  progress: () => get("progress"),
  library: () => get("library"),
  topics: () => get("topics"),
  chapter: (slug, idx) => get(`chapter/${enc(slug)}/${idx}`),
  annotations: (slug, idx) => get(`annotations/${enc(slug)}/${idx}`),
  /** 默认通知对象；书不存在（404）当作 none，不炸页面 */
  prefs: async (slug) => {
    try {
      return await get(`annotations/${enc(slug)}/prefs`);
    } catch (e) {
      return { default_notify: [], source: "none" };
    }
  },
  addAnnotation: (slug, idx, payload) => post(`annotations/${enc(slug)}/${idx}`, payload),
  saveProgress: (slug, ch, page) => save("progress", { slug, ch, page, mode: 2 }),
  setLibrary: (slug, status) => save("library", { slug, status }),
  pending: () => get("pending"),
  createTopic: (prompt) => post("topics", { prompt }),
  updateAnnotation: async (slug, idx, id, note) => {
    const r = await apiFetch(`annotations/${enc(slug)}/${idx}?id=${enc(id)}`, {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify({ note })
    });
    if (!r.ok) throw new Error(`${r.status} annotation update failed`);
    return r.json();
  },
  deleteAnnotation: async (slug, idx, id) => {
    const r = await apiFetch(`annotations/${enc(slug)}/${idx}?id=${enc(id)}`, { method: "DELETE" });
    if (!r.ok) throw new Error(`${r.status} annotation delete failed`);
    return r.json();
  },
  /** 空体 POST 只探权限；成功读到空文件错误即代表主人写权已生效。 */
  uploadAvailable: async () => {
    try {
      const r = await apiFetch("upload", { method: "POST", body: "" });
      return r.ok;
    } catch (e) {
      return false;
    }
  },
  upload: async (file) => {
    const r = await apiFetch("upload", { method: "POST", headers: { "X-Filename": encodeURIComponent(file.name) }, body: file });
    let data = null;
    try {
      data = await r.json();
    } catch (e) {
      data = null;
    }
    if (!r.ok) throw Object.assign(new Error(data && data.error || `${r.status}`), { status: r.status });
    return data;
  },
  /** 一本书全部章节的批注：[{ch, annos}]，每章一格；后来一次请求，失败整本按空处理 */
  bookAnnotations: async (book2) => {
    const got = await get(`annotations/${enc(book2.slug)}`).catch(() => []);
    const byCh = new Map((Array.isArray(got) ? got : []).map((x) => [x.ch, x.annos]));
    return book2.chapters.map((_, ch) => {
      const annos = byCh.get(ch);
      return { ch, annos: Array.isArray(annos) ? annos : [] };
    });
  }
};

// app/web/js/unread.js?v=v2
var SEEN_KEY = "nook_v2_seen";
var CHAPTERS_KEY = "nook_v2_chapters";
var OPENED_KEY = "nook_v2_opened";
var state = {
  source: "api",
  // "api" | "local"（接口不可达时）
  books: {},
  // slug → {count, bookmark_actors, items:[{annotation_id, chapter, actor, at}]}
  lastError: null
  // 最近一次 seen 失败的原因（面板上明示）
};
function readJSON(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key) || "") ?? fallback;
  } catch (e) {
    return fallback;
  }
}
function writeJSON(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (e) {
  }
}
function replyKey(anno, reply) {
  return `${anno.id}|${reply.actor}|${reply.ts}`;
}
async function refreshUnread(slug = null) {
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
function unreadOf(slug, entries) {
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
function bookmarkActors(slug) {
  if (state.source === "local") return null;
  return (state.books[slug] || { bookmark_actors: [] }).bookmark_actors.slice(0, 3);
}
async function markSeen(slug, unreadList) {
  if (!unreadList.length) return true;
  if (state.source === "local") {
    const set = new Set(readJSON(SEEN_KEY, []));
    unreadList.forEach((u) => set.add(u.key));
    writeJSON(SEEN_KEY, [...set].slice(-2e3));
    state.lastError = "接口不可达，只记在本机";
    return false;
  }
  const items = unreadList.map((u) => ({ annotation_id: u.anno.id, actor: u.reply.actor }));
  try {
    const r = await apiFetch("reader/seen", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book: slug, items })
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
      const gone2 = new Set(items.map((i) => `${i.annotation_id}|${i.actor}`));
      b.items = b.items.filter((i) => !gone2.has(`${i.annotation_id}|${i.actor}`));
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
function hasNewChapter(slug, chapterCount) {
  const map = readJSON(CHAPTERS_KEY, {});
  return slug in map && chapterCount > map[slug];
}
function seenChapterCount(slug) {
  const map = readJSON(CHAPTERS_KEY, {});
  return slug in map ? Number(map[slug]) : null;
}
function markChaptersSeen(slug, chapterCount) {
  const map = readJSON(CHAPTERS_KEY, {});
  map[slug] = chapterCount;
  writeJSON(CHAPTERS_KEY, map);
}
function lastOpenedLocal(slug) {
  return Number(readJSON(OPENED_KEY, {})[slug]) || 0;
}
function markOpened(slug) {
  const map = readJSON(OPENED_KEY, {});
  map[slug] = Date.now();
  writeJSON(OPENED_KEY, map);
}

// app/web/js/people.js?v=v2
var FALLBACK_COLOR = "rgba(28,28,28,.4)";
var HEX_RE = /^#[0-9a-f]{6}$/i;
var PEOPLE = Object.assign(/* @__PURE__ */ Object.create(null), { user: { name: "我", short: "我", color: "#f4813b" } });
var NOTIFY_CHOICES = [];
var AUTHOR_NAMES = /* @__PURE__ */ Object.create(null);
var OWNER_IDS = /* @__PURE__ */ new Set();
var VIEWER = { canManage: false };
var DEFAULT_SITE_NAME = "读书角";
var SITE = { name: DEFAULT_SITE_NAME, homeLink: null, flipSoundURL: "" };
function safeLinkURL(url) {
  if (typeof url !== "string" || !url || url.length > 2048) return null;
  if (/[\u0000-\u0020\u007f\\]/.test(url)) return null;
  if (url.startsWith("/")) return url.startsWith("//") ? null : url;
  return /^https?:\/\/[^/?#]+/i.test(url) ? url : null;
}
function applySite(raw) {
  const name = raw && typeof raw.name === "string" && raw.name.trim() ? raw.name.trim().slice(0, 40) : DEFAULT_SITE_NAME;
  const link = raw && raw.home_link;
  const label = link && typeof link.label === "string" ? link.label.trim().slice(0, 20) : "";
  const url = link ? safeLinkURL(link.url) : null;
  SITE.name = name;
  SITE.homeLink = label && url ? { label, url } : null;
  const sound = raw ? safeLinkURL(raw.flip_sound_url) : null;
  SITE.flipSoundURL = sound && sound.startsWith("/") ? sound : "";
}
function cleanPerson(raw, fallbackName) {
  const name = String(raw && raw.name || fallbackName || "").trim() || "·";
  const short = String(raw && raw.short || name[0] || "·");
  const color = raw && HEX_RE.test(String(raw.color)) ? raw.color : FALLBACK_COLOR;
  return { name, short, color };
}
function applyMembers(data) {
  const agents = Array.isArray(data && data.agents) ? data.agents : [];
  for (const k of Object.keys(PEOPLE)) delete PEOPLE[k];
  for (const k of Object.keys(AUTHOR_NAMES)) delete AUTHOR_NAMES[k];
  NOTIFY_CHOICES.length = 0;
  OWNER_IDS.clear();
  const ownerIds = data && data.owner && Array.isArray(data.owner.ids) ? data.owner.ids : [];
  for (const id of ownerIds) if (typeof id === "string" && id) OWNER_IDS.add(id);
  VIEWER.canManage = !!(data && data.viewer && data.viewer.can_manage === true);
  for (const a of agents) {
    const id = String(a && a.id || "");
    if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id) || id === "user" || PEOPLE[id]) continue;
    PEOPLE[id] = cleanPerson(a, id);
    NOTIFY_CHOICES.push(id);
    AUTHOR_NAMES[PEOPLE[id].name] = id;
  }
  PEOPLE.user = cleanPerson(data && data.owner, "我");
  applySite(data && data.site);
  if (typeof document !== "undefined" && document.documentElement) {
    const style = document.documentElement.style;
    for (const [k, v] of Object.entries(ownerTokens(PEOPLE.user.color))) style.setProperty(k, v);
  }
  return PEOPLE;
}
var OWNER_INK_GROUNDS = { light: "#EAE3D6", dark: "#322D27" };
function rgbOf(hex) {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex));
  return m ? [1, 2, 3].map((i) => parseInt(m[i], 16)) : null;
}
function luminance(rgb) {
  return rgb.map((v) => {
    v /= 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
}
function contrastRatio(a, b) {
  const [x, y] = [luminance(rgbOf(a)), luminance(rgbOf(b))].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}
function inkOn(hex, ground, toward, target = 4.5) {
  const c = rgbOf(hex) || [0, 0, 0];
  const t = toward === "white" ? [255, 255, 255] : [0, 0, 0];
  for (let k = 0; k <= 20; k++) {
    const mixed = c.map((v, i) => Math.round(v + (t[i] - v) * k / 20));
    const out = "#" + mixed.map((v) => v.toString(16).padStart(2, "0")).join("");
    if (contrastRatio(out, ground) >= target) return out;
  }
  return toward === "white" ? "#ffffff" : "#000000";
}
function ownerTokens(color) {
  const rgb = rgbOf(color);
  if (!rgb) return { "--owner": color };
  return {
    "--owner": color,
    // 目标 4.8 而不是正好 4.5：给胶囊下面那层 --owner-soft 淡底留一点余量
    "--owner-ink-light": inkOn(color, OWNER_INK_GROUNDS.light, "black", 4.8),
    "--owner-ink-dark": inkOn(color, OWNER_INK_GROUNDS.dark, "white", 4.8),
    "--owner-soft": `rgba(${rgb.join(", ")}, .07)`
  };
}
function legendKeys() {
  return ["user", ...NOTIFY_CHOICES];
}
function legendHtml(keys = legendKeys()) {
  return keys.map((k) => {
    const p = person(k);
    return `<span><i style="background:${p.color}"></i>${esc(p.name)}</span>`;
  }).join("");
}
var FORMER_MEMBER = "已不在成员表";
function person(key) {
  return PEOPLE[key] || { name: FORMER_MEMBER, short: "·", color: FALLBACK_COLOR };
}
function canManageAnnotation(anno) {
  return VIEWER.canManage && !!anno && typeof anno.owner === "string" && OWNER_IDS.has(anno.owner);
}
function authorActor(book2) {
  if (book2 && typeof book2 === "object") {
    if (typeof book2.author_id === "string" && book2.author_id) {
      return book2.author_id !== "user" && NOTIFY_CHOICES.includes(book2.author_id) ? book2.author_id : null;
    }
    return AUTHOR_NAMES[String(book2.author || "").trim()] || null;
  }
  return AUTHOR_NAMES[String(book2 || "").trim()] || null;
}
function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function avatar(key) {
  const p = person(key);
  return `<i class="avatar" style="background:${p.color}">${esc(p.short)}</i>`;
}
function chapterLabel(idx) {
  const cn = "一二三四五六七八九十";
  const n = idx + 1;
  if (n <= 10) return `第${cn[n - 1]}章`;
  if (n < 20) return `第十${cn[n - 11]}章`;
  return `第${n}章`;
}
function stripChapterNo(title) {
  return String(title || "").replace(/^第\s*[0-9一二三四五六七八九十百]+\s*[章节部分回]\s*/, "").trim() || title;
}
var toastTimer = 0;
function toast(msg) {
  let el = document.querySelector(".toast");
  if (!el) {
    el = document.createElement("div");
    el.className = "toast";
    document.body.appendChild(el);
  }
  el.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), 2400);
}

// app/web/js/store.js?v=v2
var store = {
  books: [],
  progress: {},
  library: {},
  topics: [],
  annos: {},
  // slug → [{ch, annos}]
  loadedAt: 0
};
var loadingShelf;
var loadingAnnos = /* @__PURE__ */ new Map();
var completeAnnoBooks = /* @__PURE__ */ new Set();
async function loadAll(force = false) {
  if (loadingShelf) return loadingShelf;
  if (!force && store.loadedAt && Date.now() - store.loadedAt < 15e3) return store;
  loadingShelf = Promise.all([
    api.books(),
    api.progress().catch(() => ({})),
    api.library().catch(() => ({})),
    api.topics().catch(() => []),
    refreshUnread()
  ]).then(([books, progress, library, topics]) => {
    Object.assign(store, { books, progress, library, topics, loadedAt: Date.now() });
    return store;
  }).finally(() => {
    loadingShelf = null;
  });
  return loadingShelf;
}
async function findBook(slug) {
  if (!store.loadedAt) await loadAll();
  let book2 = store.books.find((b) => b.slug === slug);
  if (!book2) {
    await loadAll(true);
    book2 = store.books.find((b) => b.slug === slug);
  }
  return book2 || null;
}
function loadBookAnnotations(book2, force = false) {
  const { slug } = book2;
  if (loadingAnnos.has(slug)) return loadingAnnos.get(slug);
  if (!force && completeAnnoBooks.has(slug)) return Promise.resolve(true);
  const loading = Promise.all([api.bookAnnotations(book2), refreshUnread(slug)]).then(([annos]) => {
    store.annos[slug] = annos;
    completeAnnoBooks.add(slug);
    return true;
  }).catch((error) => {
    console.warn(`[annotations] ${slug} 暂时读不到：`, error?.message || error);
    return false;
  }).finally(() => {
    loadingAnnos.delete(slug);
  });
  loadingAnnos.set(slug, loading);
  return loading;
}
async function reloadChapterAnnos(slug, ch) {
  await loadingAnnos.get(slug);
  const annos = await api.annotations(slug, ch).catch(() => []);
  const list = store.annos[slug] || (store.annos[slug] = []);
  list[ch] = { ch, annos: Array.isArray(annos) ? annos : [] };
  return list[ch].annos;
}
function bookEntries(slug, kind = null) {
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
function annoKind(anno) {
  if (anno.kind === "highlight" || anno.kind === "thought") return anno.kind;
  return String(anno.note || "").trim() ? "thought" : "highlight";
}
function bookUnread(slug, kind = null) {
  return unreadOf(slug, bookEntries(slug, kind));
}
function ribbonsOf(slug) {
  const fromApi = bookmarkActors(slug);
  if (fromApi) return fromApi;
  const actors = [];
  for (const u of bookUnread(slug)) {
    if (!actors.includes(u.reply.actor)) actors.push(u.reply.actor);
    if (actors.length === 3) break;
  }
  return actors;
}
function isOurs(book2) {
  return !!book2.author;
}
function bookStatus(book2) {
  const lib = store.library[book2.slug];
  if (lib === "finished") return "finished";
  if (lib === "reading" || store.progress[book2.slug]) return "reading";
  return "unread";
}
function serialTag(book2) {
  if (!isOurs(book2)) return null;
  const actor = authorActor(book2);
  for (const topic of store.topics) {
    const claim = actor && topic.claims && topic.claims[actor];
    if (claim && claim.title === book2.title && claim.status === "completed") return "完结";
  }
  return "连载";
}
function seenChapters(raw) {
  if (raw && Array.isArray(raw.seen)) return raw.seen.filter((i) => Number.isInteger(i) && i >= 0);
  const p = raw && (raw.furthest || raw);
  const last = p && Number.isInteger(p.ch) ? Math.min(p.ch, 4999) : -1;
  return Array.from({ length: last + 1 }, (_, i) => i);
}
function progressOf(book2) {
  const raw = store.progress[book2.slug];
  const p = raw && (raw.furthest || raw);
  const total = book2.chapters.length;
  if (!p || !(p.ch < total)) return { ch: 0, total, ratio: 0, started: false, seen: [] };
  return { ch: p.ch, total, ratio: Math.min(1, (p.ch + 1) / total), started: true, seen: seenChapters(raw) };
}
function resumeOf(book2) {
  const raw = store.progress[book2.slug];
  const p = raw && (raw.resume || raw);
  return p && p.ch < book2.chapters.length ? p.ch : null;
}
function newChapterDot(book2) {
  return isOurs(book2) && hasNewChapter(book2.slug, book2.chapters.length);
}
var YEAR_FMT = new Intl.DateTimeFormat("en", { timeZone: "Asia/Taipei", year: "numeric" });
function dayText(raw, now) {
  const m = typeof raw === "string" ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw) : null;
  if (!m) return "";
  const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (month < 1 || month > 12 || day < 1 || day > days[month - 1]) return "";
  return year === Number(YEAR_FMT.format(now)) ? `${month}/${day}` : `${year}/${month}/${day}`;
}
function slotOf(book2, field, i) {
  return book2 && Array.isArray(book2[field]) ? book2[field][i] : null;
}
function chapterDay(book2, i, now = /* @__PURE__ */ new Date()) {
  return dayText(slotOf(book2, "chapter_dates", i), now);
}
function chapterDateLabel(book2, i, now = /* @__PURE__ */ new Date()) {
  const told = dayText(slotOf(book2, "chapter_told_dates", i), now);
  if (told) return `讲于 ${told}`;
  const shelved = chapterDay(book2, i, now);
  return shelved ? `上架于 ${shelved}` : "";
}
function counts(slug) {
  const entries = bookEntries(slug);
  return {
    highlight: entries.filter((e) => annoKind(e.anno) === "highlight").length,
    thought: entries.filter((e) => annoKind(e.anno) === "thought").length,
    unread: bookUnread(slug).length
  };
}
function lastReadAt(book2) {
  const p = store.progress[book2.slug];
  if (p && Number(p.ts) > 0) return Number(p.ts) * 1e3;
  return lastOpenedLocal(book2.slug);
}

// app/web/js/covers.js?v=v2
var KEY = "nook_v2_covers";
var MAX_RECORDS = 400;
var resolved = /* @__PURE__ */ new Map();
var pending = /* @__PURE__ */ new Map();
var book = null;
function coverURL(slug) {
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
  } catch (e) {
  }
  return book;
}
function remember(url, has) {
  const map = readBook();
  delete map[url];
  map[url] = has ? 1 : 0;
  const keys = Object.keys(map);
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_RECORDS))) delete map[k];
  try {
    localStorage.setItem(KEY, JSON.stringify(map));
  } catch (e) {
  }
}
function coverRecord(slug) {
  const v = readBook()[coverURL(slug)];
  return v === 0 || v === 1 ? v : null;
}
function probe(url) {
  return new Promise((res) => {
    const img = new Image();
    img.fetchPriority = "low";
    img.onload = () => res("ok");
    img.onerror = () => {
      fetch(url, { credentials: "same-origin", cache: "no-store" }).then((r) => res(r.status === 404 || r.status === 410 ? "none" : "unknown")).catch(() => res("unknown"));
    };
    img.src = url;
  });
}
function coverOf(slug) {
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
function coverSync(slug) {
  if (resolved.has(slug)) return resolved.get(slug);
  const rec = coverRecord(slug);
  if (rec === 1) return { cover: coverURL(slug), known: true };
  if (rec === 0) return { cover: null, known: true };
  return { cover: null, known: false };
}
function coverProbed(slug) {
  return resolved.has(slug);
}

// app/web/js/shelf.js?v=v2
var COVER_CONCURRENCY = 3;
function linenOf() {
  return "linen-plain";
}
function legendHtml2() {
  const keys = [...Object.keys(PEOPLE).filter((k) => k !== "user"), "user"];
  const items = keys.map((k) => `<span><i style="background:${PEOPLE[k].color}"></i>${esc(PEOPLE[k].name)}</span>`).join("");
  return `<div class="legend"><span>书签 = 有人找你：</span>${items}</div>`;
}
function ribbonsHtml(actors) {
  if (!actors.length) return "";
  return `<div class="ribbons">${actors.map((a) => `<i class="ribbon" style="background:${person(a).color}"></i>`).join("")}</div>`;
}
function imgLayerHtml(book2, art, extra = "") {
  const tag = serialTag(book2);
  return `<div class="cover-inner paper-grain is-img${extra}">${tag ? `<span class="cover-tag">${tag}</span>` : ""}<div class="cover-top"><div class="cover-title">${esc(book2.title)}</div>${book2.author ? `<div class="cover-author">${esc(book2.author)}</div>` : ""}</div><div class="cover-art" style="background-image:url('${art.cover}')"></div></div>`;
}
function linenLayerHtml(book2) {
  const tag = serialTag(book2);
  return `<div class="cover-inner paper-grain is-linen">${tag ? `<span class="cover-tag">${tag}</span>` : ""}<div class="foil-block"><span class="foil-rule"></span><div class="foil-title">${esc(book2.title)}</div>${book2.author ? `<div class="foil-author">${esc(book2.author)}</div>` : ""}</div><div class="foil-foot">${book2.chapters.length} 章</div></div>`;
}
function coverHtml(book2, art) {
  const cls = art.cover ? "cover" : `cover no-img ${linenOf(book2)}`;
  return `<div class="${cls}" data-cover="${esc(book2.slug)}">${ribbonsHtml(ribbonsOf(book2.slug))}${art.cover ? imgLayerHtml(book2, art) : linenLayerHtml(book2)}</div>`;
}
function footHtml(book2) {
  const p = progressOf(book2);
  let text;
  if (bookStatus(book2) === "finished") text = `读完了<span class="lg"> · 共 ${p.total} 章</span>`;
  else if (p.started) text = `<span class="lg">读到 </span>${p.ch + 1}/${p.total}<span class="lg"> </span>章`;
  else text = `共 ${p.total} 章`;
  return `<div class="book-foot"><span class="prog">${text}</span>${newChapterDot(book2) ? `<span class="badge-new">新章</span>` : ""}</div>`;
}
function bookHtml(book2) {
  const tag = serialTag(book2);
  const title = `${book2.title}${book2.author ? " · " + book2.author + " 著" : ""}${tag ? " · " + tag : ""}`;
  return `<a class="book" href="#/book/${encodeURIComponent(book2.slug)}" title="${esc(title)}" aria-label="${esc(title)}" data-slug="${esc(book2.slug)}">${coverHtml(book2, coverSync(book2.slug))}${footHtml(book2)}</a>`;
}
function groupHtml(name, books) {
  const body = books.length ? `<div class="shelf-grid">${books.map(bookHtml).join("")}</div>` : `<div class="shelf-empty">这一格还空着</div>`;
  return `<section class="shelf-sec"><div class="sec-bar"><span class="sec-title">${name}</span><span class="sec-count">${books.length} 本</span></div>${body}</section>`;
}
function readingNow(books = store.books) {
  return books.filter((b) => bookStatus(b) === "reading" && (store.progress[b.slug] || lastReadAt(b) > 0)).sort((a, b) => lastReadAt(b) - lastReadAt(a));
}
function resumeTarget(book2) {
  const p = progressOf(book2);
  const r = resumeOf(book2);
  return { ch: r !== null ? r : p.started ? p.ch : 0, p };
}
function thumbHtml(book2, art) {
  const cls = art.cover ? "now-thumb has-img" : `now-thumb no-img ${linenOf(book2)}`;
  return `<div class="${cls}" data-thumb="${esc(book2.slug)}">${art.cover ? `<div class="art" style="background-image:url('${art.cover}')"></div>` : ""}</div>`;
}
function nowCardHtml(book2) {
  const { ch, p } = resumeTarget(book2);
  const pct = p.started ? Math.round(p.ratio * 100) : 0;
  const who = book2.author ? `${esc(book2.author)} 著` : "导入的书";
  const where = p.started ? `读到第 ${p.ch + 1} / ${p.total} 章` : `共 ${p.total} 章`;
  return `<a class="now-card paper-grain" href="#/read/${encodeURIComponent(book2.slug)}/${ch}" data-resume="${esc(book2.slug)}" data-ch="${ch}">
    ${thumbHtml(book2, coverSync(book2.slug))}
    <div class="now-info">
      <div class="now-top-line"><span class="now-title">${esc(book2.title)}</span>${newChapterDot(book2) ? `<span class="badge-new">新章</span>` : ""}</div>
      <div class="now-meta">${who}　·　${where}</div>
      <div class="now-prog"><i style="width:${pct}%"></i></div>
    </div>
    <span class="now-go">继续读 →</span></a>`;
}
function mobileResumeHtml(book2) {
  const { ch, p } = resumeTarget(book2);
  const chip = newChapterDot(book2) ? "新章" : "在读";
  return `<a class="mobile-resume paper-grain" href="#/read/${encodeURIComponent(book2.slug)}/${ch}" data-resume="${esc(book2.slug)}" data-ch="${ch}">
    <span class="mr-left"><span class="badge-new">${chip}</span><span class="mr-t">${esc(book2.title)}</span>${p.started ? `<span class="mr-ch">第 ${p.ch + 1}/${p.total} 章</span>` : ""}</span><span class="mr-go">续读 →</span></a>`;
}
function resumeHtml(reading) {
  if (!reading.length) return "";
  return `<div class="desk-now">${reading.slice(0, 2).map(nowCardHtml).join("")}</div>${mobileResumeHtml(reading[0])}`;
}
function fadeInLayer(el, layerHtml, finalClass) {
  const under = [...el.children].filter((c) => !c.classList.contains("ribbons"));
  el.insertAdjacentHTML("beforeend", layerHtml);
  const layer = el.lastElementChild;
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    under.forEach((c) => c.remove());
    layer.classList.remove("fade-layer", "fade-in");
    el.className = finalClass;
  };
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
    finish();
    return;
  }
  layer.addEventListener("transitionend", finish, { once: true });
  setTimeout(finish, 450);
  requestAnimationFrame(() => requestAnimationFrame(() => layer.classList.add("fade-in")));
}
function fillCovers(root2, books, isCurrent = () => true) {
  const bySlug = new Map(books.map((b) => [b.slug, b]));
  const slots = [...root2.querySelectorAll("[data-cover], [data-thumb]")];
  const slugs = [...new Set(slots.map((el) => el.dataset.cover || el.dataset.thumb))].filter((slug) => bySlug.has(slug) && !coverProbed(slug));
  const attached = (el) => isCurrent() && el.isConnected && root2.contains(el);
  let index = 0;
  async function fillNext() {
    while (index < slugs.length && isCurrent()) {
      const slug = slugs[index++];
      const art = await coverOf(slug).catch(() => null);
      if (!art || !art.cover || !isCurrent()) continue;
      const book2 = bySlug.get(slug);
      for (const el of slots) {
        if (!attached(el) || !el.classList.contains("no-img")) continue;
        if (el.dataset.cover === slug) fadeInLayer(el, imgLayerHtml(book2, art, " fade-layer"), "cover");
        else if (el.dataset.thumb === slug) fadeInLayer(el, `<div class="art fade-layer" style="background-image:url('${art.cover}')"></div>`, "now-thumb has-img");
      }
    }
  }
  for (let i = 0; i < Math.min(slugs.length, COVER_CONCURRENCY); i++) void fillNext();
}
async function renderShelf(root2, isCurrent = () => true) {
  root2.innerHTML = `<div class="loading label">整理书架中…</div>`;
  await loadAll(true);
  if (!isCurrent()) return;
  const ours = store.books.filter(isOurs);
  const imported = store.books.filter((b) => !isOurs(b));
  const order = { reading: 0, unread: 1, finished: 2 };
  const sortBooks = (arr) => arr.sort((a, b) => order[bookStatus(a)] - order[bookStatus(b)] || lastReadAt(b) - lastReadAt(a) || String(b.updated || b.created || "").localeCompare(String(a.updated || a.created || "")));
  sortBooks(ours);
  sortBooks(imported);
  const serial = ours.filter((b) => serialTag(b) === "连载").length;
  const unread = store.books.reduce((n, b) => n + (state.books[b.slug]?.count || 0), 0);
  const unreadLabel = state.source === "api" ? `你有 <b>${unread}</b> 条待看` : "待看汇总暂不可用";
  root2.innerHTML = `
    <div class="page-wide shelf-page">
      <div class="page-head">
        <div><h1>书架</h1><div class="sub">${serial} 本在连载　·　${unreadLabel}</div></div>
        ${legendHtml2()}
      </div>
      ${resumeHtml(readingNow())}
      ${groupHtml("我们写的", ours)}
      ${groupHtml("导入的书", imported)}
      ${store.books.length ? "" : `<div class="shelf-foot">书架还空着，去<a href="#/upload">添书</a>传一本 txt。</div>`}
    </div>`;
  fillCovers(root2, store.books, isCurrent);
}

// app/web/js/book.js?v=v2
function dayTag(book2, i) {
  const day = chapterDateLabel(book2, i);
  return day ? `<span class="d">${esc(day)}</span>` : "";
}
function unreadByChapter(slug) {
  const map = {};
  for (const u of bookUnread(slug)) map[u.ch] = (map[u.ch] || 0) + 1;
  return map;
}
function tocRight(i, { byCh, prog, opened, newFrom }) {
  if (byCh[i]) return `<span class="badge-new">${byCh[i]} 条给你</span>`;
  if (newFrom !== null && i >= newFrom && !opened.has(i)) return `<span class="badge-new">新章</span>`;
  if (prog.started && i === prog.ch) return `<span class="r">读到这里</span>`;
  if (prog.started && opened.has(i)) return `<span class="r">读过</span>`;
  return "";
}
async function renderBook(root2, slug, isCurrent = () => true) {
  root2.innerHTML = `<div class="loading label">翻开中…</div>`;
  const book2 = await findBook(slug);
  if (!isCurrent()) return;
  if (!book2) {
    root2.innerHTML = `<div class="err">没找到这本书。<a href="#/">← 回书架</a></div>`;
    return;
  }
  const total = book2.chapters.length;
  const before = seenChapterCount(slug);
  markChaptersSeen(slug, total);
  const newFrom = before !== null && total > before ? before : null;
  const art = coverSync(slug);
  if (total) api.chapter(slug, 0).then((first) => {
    if (!isCurrent()) return;
    const lines = String(first.text || "").split("\n").map((s) => s.trim()).filter(Boolean);
    const line = lines.find((s) => s.length >= 8 && !/[：:]$/.test(s)) || lines[0] || "";
    const tagline = root2.querySelector(".book-hero-quote");
    if (!tagline) return;
    tagline.textContent = line.length > 48 ? line.slice(0, 48) + "…" : line;
    tagline.hidden = !line;
  }).catch(() => {
  });
  const prog = progressOf(book2);
  const tag = serialTag(book2);
  const status = bookStatus(book2);
  const subParts = [
    book2.author ? `${esc(book2.author)} 著` : "导入的书",
    tag ? tag === "连载" ? "连载中" : "已完结" : status === "finished" ? "读完了" : "",
    `共 ${total} 章`
  ].filter(Boolean);
  const updated = book2.updated || book2.created || "";
  const ctx3 = { prog, opened: new Set(prog.seen), newFrom, byCh: {} };
  const toc = () => book2.chapters.map((title, i) => {
    const cur = prog.started && i === prog.ch;
    return `<li class="${cur ? "cur" : ""}" data-ch="${i}"><span class="tl"><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(title)}${dayTag(book2, i)}</span>${tocRight(i, ctx3)}</li>`;
  }).join("");
  ctx3.byCh = unreadByChapter(slug);
  const resume = resumeOf(book2);
  const nextCh = resume !== null ? resume : prog.started ? prog.ch : 0;
  root2.innerHTML = `
    <div class="page-wide book-page">
      <div class="book-layout">
        <aside class="book-left">
          <section class="book-hero paper-grain${art.cover ? " has-img" : ""}">
            <div class="bgart"${art.cover ? ` style="background-image:url('${art.cover}')"` : ""}></div><div class="bgfade"></div>
            <div class="book-hero-body">
              <h1>${esc(book2.title)}</h1>
              <div class="sub">${subParts.join("　·　")}</div>
              <div class="book-hero-quote" hidden></div>
              <div class="book-hero-stats">${updated ? `<span>更新：${esc(updated)}</span>` : ""}</div>
              <button type="button" class="btn-primary" id="cont">${prog.started ? "继续读" : "开始读"}　${esc(chapterLabel(nextCh))}</button>
            </div>
          </section>
        </aside>
        <section class="toc-panel">
          <div class="toc-panel-head"><span class="t">章节目录</span><span class="c">${prog.started ? `读到第 ${prog.ch + 1} / ${total} 章` : `共 ${total} 章`}</span></div>
          <ul class="toc toc-list" id="toc">${toc()}</ul>
        </section>
      </div>
    </div>`;
  const go = (ch) => {
    location.hash = `#/read/${encodeURIComponent(slug)}/${ch}`;
  };
  root2.querySelector("#cont").addEventListener("click", () => go(nextCh));
  root2.querySelector("#toc").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-ch]");
    if (li) go(Number(li.dataset.ch));
  });
  loadBookAnnotations(book2, true).then((loaded) => {
    if (!loaded || !isCurrent()) return;
    const c = counts(slug);
    root2.querySelector(".book-hero-stats").insertAdjacentHTML(
      "beforeend",
      `<span>划线 ${c.highlight}</span><span>想法 ${c.thought}</span>${c.unread ? `<span class="hl-owner">给你的 ${c.unread}</span>` : ""}`
    );
    ctx3.byCh = unreadByChapter(slug);
    root2.querySelector("#toc").innerHTML = toc();
  });
  if (!art.known) coverOf(slug).then(({ cover }) => {
    if (!cover || !isCurrent()) return;
    const hero = root2.querySelector(".book-hero");
    if (!hero) return;
    hero.querySelector(".bgart").style.backgroundImage = `url('${cover}')`;
    hero.classList.add("has-img");
  });
}

// app/web/js/panel.js?v=v2
var TAB_NAME = { highlight: "划线", thought: "想法" };
function ownerActions(anno) {
  if (!canManageAnnotation(anno)) return "";
  return `<div class="owner-actions"><button type="button" data-anno-action="edit">编辑</button>
    <button type="button" data-anno-action="delete">删除</button></div>`;
}
var gone = (anno) => anno.anchor_gone ? `<span class="gone">原句已改</span>` : "";
function itemHtml(entry, isUnread, curCh) {
  const { anno, ch } = entry;
  const kind = annoKind(anno);
  const replies = (anno.replies || []).filter((r) => r.actor);
  const jump = ch !== curCh || isUnread ? `<div class="jump">${esc(chapterLabel(ch))}${Number.isInteger(anno.p) ? ` · 第 ${anno.p + 1} 段` : ""} →</div>` : "";
  if (isUnread) {
    const r = entry.reply;
    return `<div class="item" data-id="${esc(anno.id)}" data-ch="${ch}">
      <div class="who">${avatar(r.actor)}${esc(person(r.actor).name)} 回复了你<span class="new">新</span></div>
      <div class="q">${esc(anno.anchor)}${gone(anno)}</div>
      ${anno.note ? `<div class="t" style="color:var(--mute)">${esc(anno.note)}</div>` : ""}
      <div class="re"><div class="t">${esc(r.text)}</div></div>${ownerActions(anno)}${jump}</div>`;
  }
  const to = Array.isArray(anno.notify) ? anno.notify.length ? `　→ ${anno.notify.map((k) => person(k).name).join("、")}` : "　→ 只收藏" : "";
  return `<div class="item" data-id="${esc(anno.id)}" data-ch="${ch}">
    <div class="who">${avatar("user")}${esc(person("user").name)} 的${TAB_NAME[kind]}${esc(to)}</div>
    <div class="q" style="border-color:var(--owner)">${esc(anno.anchor)}${gone(anno)}</div>
    ${anno.note ? `<div class="t">${esc(anno.note)}</div>` : ""}
    ${replies.map((r) => `<div class="re"><div class="who">${avatar(r.actor)}${esc(person(r.actor).name)} 回复</div><div class="t">${esc(r.text)}</div></div>`).join("")}
    ${ownerActions(anno)}${jump}</div>`;
}
function panelBody(slug, kind, curCh) {
  const unread = bookUnread(slug, kind);
  const cur = bookEntries(slug, kind).filter((e) => e.ch === curCh).reverse();
  let html = "";
  if (unread.length) {
    html += `<div class="panel-sec"><span>给你的 · 未读 ${unread.length}</span><span>点一条跳到原文</span></div>`;
    html += unread.map((u) => itemHtml(u, true, curCh)).join("");
    html += `<div class="sep"></div>`;
  }
  html += `<div class="panel-sec"><span>本章 · ${esc(chapterLabel(curCh))}</span><span>${cur.length}</span></div>`;
  html += cur.length ? `<div class="cur-chap">${cur.map((e) => itemHtml(e, false, curCh)).join("")}</div>` : `<div class="none">这一章还没有${TAB_NAME[kind]}。选中一段文字就能${kind === "thought" ? "写想法" : "划线"}。</div>`;
  return { html, unread };
}
function tabsHtml(slug, active, curCh) {
  return `<div class="ptabs">${["highlight", "thought"].map((k) => {
    const n = bookEntries(slug, k).filter((e) => e.ch === curCh).length;
    const has = bookUnread(slug, k).length > 0;
    return `<button type="button" data-tab="${k}" class="${k === active ? "on" : ""} ${has ? "has" : ""}">${TAB_NAME[k]} ${n}</button>`;
  }).join("")}</div>`;
}
function mountPanel(container, { slug, curCh, tab, onJump: onJump2, onSeen, onMutated }) {
  let active = tab || "thought";
  const render = async () => {
    const { html, unread } = panelBody(slug, active, curCh);
    container.innerHTML = tabsHtml(slug, active, curCh) + `<div class="hr" style="margin-top:0"></div><div class="panel">${html}</div>`;
    if (!unread.length) return;
    const ok = await markSeen(slug, unread);
    if (!ok) container.querySelector(".panel").insertAdjacentHTML("afterbegin", `<div class="sync-note">${state.lastError || "已读没同步到服务器"}</div>`);
    if (onSeen) onSeen();
  };
  container.addEventListener("click", (e) => {
    const t = e.target.closest("[data-tab]");
    if (t) {
      active = t.dataset.tab;
      render();
      return;
    }
    const it = e.target.closest(".item[data-id]");
    const action = e.target.closest("[data-anno-action]");
    if (action && it) {
      e.stopPropagation();
      const anno = bookEntries(slug, active).find((entry) => entry.anno.id === it.dataset.id)?.anno;
      if (!canManageAnnotation(anno)) return;
      if (action.dataset.annoAction === "edit") {
        const note = window.prompt("编辑这条批注", anno.note || "");
        if (note === null) return;
        api.updateAnnotation(slug, Number(it.dataset.ch), anno.id, note).then(() => reloadChapterAnnos(slug, Number(it.dataset.ch))).then(() => {
          render();
          if (onMutated) onMutated();
        }).catch((err) => toast(`没改上（${err.message}）`));
      } else if (window.confirm("删除这条批注？")) {
        api.deleteAnnotation(slug, Number(it.dataset.ch), anno.id).then(() => reloadChapterAnnos(slug, Number(it.dataset.ch))).then(() => {
          render();
          if (onMutated) onMutated();
        }).catch((err) => toast(`没删掉（${err.message}）`));
      }
      return;
    }
    if (it && onJump2) onJump2(Number(it.dataset.ch), it.dataset.id);
  });
  render();
  return { render, setTab: (k) => {
    active = k;
    render();
  } };
}

// app/web/js/sheet.js?v=v2
var current = null;
function openSheet(html, opts = {}) {
  closeSheet();
  const overlay = document.getElementById("overlay");
  const el = document.createElement("div");
  el.className = "sheet" + (opts.className ? " " + opts.className : "");
  el.innerHTML = html;
  document.body.appendChild(el);
  overlay.hidden = false;
  overlay.onclick = () => closeSheet();
  el.addEventListener("click", (e) => {
    if (e.target.closest("[data-close]")) closeSheet();
  });
  current = { el, onClose: opts.onClose };
  return el;
}
function closeSheet() {
  if (!current) return;
  const { el, onClose } = current;
  current = null;
  el.remove();
  document.getElementById("overlay").hidden = true;
  if (onClose) onClose();
}
function sheetOpen() {
  return !!current;
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeSheet();
});

// app/web/js/compose.js?v=v2
function chipHtml(key, on) {
  const p = PEOPLE[key];
  return `<button type="button" class="chip ${on ? "on" : ""}" data-actor="${esc(key)}"><i style="background:${p.color}"></i>${esc(p.name)}</button>`;
}
function labelFor(kind, chosen) {
  const verb = kind === "thought" ? "留下想法" : "划线";
  if (!chosen.length) return `${verb} · 只收藏`;
  if (NOTIFY_CHOICES.length > 1 && chosen.length === NOTIFY_CHOICES.length) return `${verb} · 通知全部成员`;
  return `${verb} · 通知${chosen.map((k) => PEOPLE[k].name).join("、")}`;
}
async function openCompose(opts) {
  const { slug, ch, anchor, kind } = opts;
  const prefs = await api.prefs(slug);
  const chosen = new Set((prefs.default_notify || []).filter((k) => NOTIFY_CHOICES.includes(k)));
  const isAuthor = (k) => opts.book && opts.book.authorActor === k;
  const sourceHint = { last: "默认沿用了这本书上次的选择。", author: "默认勾了作者。", none: "导入的书默认不通知谁。" }[prefs.source] || "";
  const html = `
    <div class="compose">
      <button class="close" data-close aria-label="关闭">×</button>
      <div class="label">${kind === "thought" ? "写想法" : "划线"}</div>
      <div class="quote" style="margin-top:10px">${esc(anchor)}</div>
      ${kind === "thought" ? `<textarea class="input" id="note" placeholder="这里写你的想法"></textarea>` : `<div style="height:14px"></div>`}
      <div class="label" ${NOTIFY_CHOICES.length ? "" : "hidden"}>通知谁看　（可多选）</div>
      <div class="chips" id="chips" ${NOTIFY_CHOICES.length ? "" : "hidden"}>
        ${NOTIFY_CHOICES.map((k) => chipHtml(k, chosen.has(k))).join("")}
        ${NOTIFY_CHOICES.length > 1 ? `<button type="button" class="chip ${chosen.size === NOTIFY_CHOICES.length ? "on" : ""}" data-actor="family">全部</button>` : ""}
      </div>
      <div class="hint" id="hint"></div>
      <button class="btn" id="save"></button>
      <div class="only-hint" id="only" hidden>只收藏，不通知任何人</div>
    </div>`;
  const sheet = openSheet(html);
  const chips = sheet.querySelector("#chips");
  const btn = sheet.querySelector("#save");
  const hint = sheet.querySelector("#hint");
  const only = sheet.querySelector("#only");
  const note = sheet.querySelector("#note");
  const sync = () => {
    const list = NOTIFY_CHOICES.filter((k) => chosen.has(k));
    chips.querySelectorAll(".chip[data-actor]").forEach((c) => {
      const k = c.dataset.actor;
      c.classList.toggle("on", k === "family" ? list.length === NOTIFY_CHOICES.length : chosen.has(k));
      if (isAuthor(k) && !c.textContent.includes("作者")) c.insertAdjacentText("beforeend", " · 作者");
    });
    btn.textContent = labelFor(kind, list);
    only.hidden = list.length > 0;
    hint.textContent = list.length ? `${sourceHint}同一本书下次会沿用这次的选择。` : `${sourceHint}都不勾 = 只收藏，不通知任何人。`;
  };
  chips.addEventListener("click", (e) => {
    const c = e.target.closest(".chip[data-actor]");
    if (!c) return;
    const k = c.dataset.actor;
    if (k === "family") {
      if (chosen.size === NOTIFY_CHOICES.length) chosen.clear();
      else NOTIFY_CHOICES.forEach((x) => chosen.add(x));
    } else if (chosen.has(k)) chosen.delete(k);
    else chosen.add(k);
    sync();
  });
  sync();
  if (note) setTimeout(() => note.focus(), 80);
  btn.addEventListener("click", async () => {
    const text = note ? note.value.trim() : "";
    if (kind === "thought" && !text) {
      note.focus();
      toast("想法还空着");
      return;
    }
    const list = NOTIFY_CHOICES.filter((k) => chosen.has(k));
    const payload = { anchor, note: text, who: "user", notify: list.length && list.length === NOTIFY_CHOICES.length ? ["family"] : list };
    if (Number.isInteger(opts.p) && Number.isInteger(opts.o)) {
      payload.p = opts.p;
      payload.o = opts.o;
    }
    btn.disabled = true;
    try {
      await api.addAnnotation(slug, ch, payload);
      closeSheet();
      toast(list.length ? `已${kind === "thought" ? "留下想法" : "划线"}，通知了${NOTIFY_CHOICES.length > 1 && list.length === NOTIFY_CHOICES.length ? "全部成员" : list.map((k) => PEOPLE[k].name).join("、")}` : "只收藏了，没通知任何人");
      if (opts.onSaved) opts.onSaved();
    } catch (e) {
      btn.disabled = false;
      toast(e.status === 400 ? "没存上：通知对象不对" : `没存上（${e.message}）`);
    }
  });
}

// app/web/js/settings.js?v=v2
var KEY2 = "nook_v2_settings";
var DEFAULTS = { fontSize: "m", pageStyle: "default", paperTheme: "day", defaultTheme: "day", flipSound: "on" };
var SECTIONS = [
  {
    id: "fontSize",
    label: "字号",
    type: "choice",
    options: [["s", "小"], ["m", "中"], ["l", "大"], ["xl", "特大"]]
  },
  {
    id: "pageStyle",
    label: "页面风格",
    type: "choice",
    options: [["default", "默认"], ["paper", "纸书"]]
  },
  {
    id: "defaultTheme",
    label: "明暗",
    type: "choice",
    onlyWhen: { pageStyle: "default" },
    options: [["day", "日间"], ["night", "夜间"]]
  },
  {
    id: "paperTheme",
    label: "明暗",
    type: "choice",
    onlyWhen: { pageStyle: "paper" },
    options: [["day", "日间"], ["night", "夜间"]]
  },
  {
    id: "flipSound",
    label: "翻页声",
    type: "choice",
    onlyWhen: { pageStyle: "paper" },
    options: [["on", "开"], ["off", "关"]]
  }
];
function getSettings() {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY2) || "{}") };
  } catch (e) {
    return { ...DEFAULTS };
  }
}
function setSetting(id, value) {
  const prev = getSettings();
  const next = { ...prev, [id]: value };
  try {
    localStorage.setItem(KEY2, JSON.stringify(next));
  } catch (e) {
  }
  apply(next);
  if (typeof window !== "undefined" && typeof CustomEvent === "function") {
    window.dispatchEvent(new CustomEvent("nook:settings", { detail: { id, value, prev, settings: next } }));
  }
  return next;
}
function themeOf(settings = getSettings()) {
  const paper = settings.pageStyle === "paper";
  const night = (paper ? settings.paperTheme : settings.defaultTheme) === "night";
  return `${paper ? "paper" : "default"}-${night ? "night" : "day"}`;
}
var THEME_LABELS = { "default-day": "默认 · 日间", "default-night": "默认 · 夜间", "paper-day": "纸书 · 日间", "paper-night": "纸书 · 夜间" };
function apply(settings = getSettings()) {
  const ds = document.documentElement.dataset;
  ds.fontSize = settings.fontSize || "m";
  ds.theme = themeOf(settings);
  if (settings.pageStyle === "paper") {
    ds.pageStyle = "paper";
    ds.paperTheme = settings.paperTheme === "night" ? "night" : "day";
  } else {
    delete ds.pageStyle;
    delete ds.paperTheme;
  }
}
function visibleFor(sec, cur) {
  if (!sec.onlyWhen) return true;
  return Object.entries(sec.onlyWhen).every(([k, v]) => cur[k] === v);
}
function openSettings() {
  const cur = getSettings();
  const html = `<button class="close" data-close aria-label="关闭">×</button><div class="label">阅读设置</div>
    <div class="settings">${SECTIONS.map((sec) => `
      <div class="set-row" data-sec="${sec.id}"${visibleFor(sec, cur) ? "" : " hidden"}>
        <div class="set-name">${sec.label}</div>
        <div class="set-opts">${sec.options.map(([v, name]) => `<button type="button" class="opt ${cur[sec.id] === v ? "on" : ""}" data-v="${v}">${name}</button>`).join("")}</div>
      </div>`).join("")}
    </div>`;
  const el = openSheet(html, { className: "settings-sheet" });
  el.addEventListener("click", (e) => {
    const b = e.target.closest(".opt[data-v]");
    if (!b) return;
    const row = b.closest(".set-row");
    const next = setSetting(row.dataset.sec, b.dataset.v);
    row.querySelectorAll(".opt").forEach((o) => o.classList.toggle("on", o === b));
    SECTIONS.forEach((sec) => {
      const r = el.querySelector(`.set-row[data-sec="${sec.id}"]`);
      if (r) r.hidden = !visibleFor(sec, next);
    });
  });
}
apply();

// app/web/js/chapter-media.js?v=v2
var IDLE_MS = 5e3;
var RING_C = 2 * Math.PI * 15;
var cache = {};
function chapterBase(slug, ch) {
  return `${assetURL(`covers/${encodeURIComponent(slug)}/chapters`)}/${ch}`;
}
async function loadChapterMedia(slug, ch) {
  const key = `${slug}/${ch}`;
  if (cache[key]) return cache[key];
  const dir = chapterBase(slug, ch);
  const media = { banner: null, audio: [], images: [], base: dir };
  try {
    const r = await fetch(`${dir}.json`, { credentials: "same-origin" });
    if (r.ok) {
      const j = await r.json();
      if (j && typeof j === "object") {
        if (Array.isArray(j.images)) media.images = j.images;
        if (j.banner) media.banner = `${dir}/${String(j.banner)}`;
        if (Array.isArray(j.audio)) {
          for (const a of j.audio) {
            if (!a || !a.src) continue;
            const d = Number(a.dur);
            media.audio.push({ src: `${dir}/${String(a.src)}`, dur: Number.isFinite(d) && d > 0 ? d : 0 });
          }
        }
      }
    }
  } catch (e) {
  }
  cache[key] = media;
  return media;
}
var ICON_PLAY = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.6v10.8L13.8 8z"></path></svg>`;
var ICON_PAUSE = `<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3.6" y="2.8" width="3.2" height="10.4"></rect><rect x="9.2" y="2.8" width="3.2" height="10.4"></rect></svg>`;
function mmss(s) {
  s = Math.max(0, Math.floor(Number(s) || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}
function playerHtml() {
  return `<div class="pm">
    <button type="button" class="pm-play" aria-label="播放">
      <svg class="pm-ring" viewBox="0 0 36 36" aria-hidden="true">
        <circle class="pm-ring-bg" cx="18" cy="18" r="15"></circle>
        <circle class="pm-ring-fg" cx="18" cy="18" r="15"></circle>
      </svg>
      <span class="pm-ico"></span>
    </button>
    <div class="pm-bar">
      <button type="button" class="pm-toggle" aria-label="播放/暂停"></button>
      <span class="pm-seg"></span>
      <input class="pm-range" type="range" min="0" max="1" step="0.1" value="0" aria-label="进度">
      <span class="pm-time"></span>
    </div>
  </div>`;
}
function openLightbox(src) {
  const el = document.createElement("div");
  el.className = "banner-lightbox";
  el.innerHTML = `<button type="button" class="lb-close" aria-label="关闭">×</button><img alt="">`;
  el.querySelector("img").src = src;
  el.addEventListener("click", (e) => {
    if (e.target === el || e.target.closest(".lb-close")) el.remove();
  });
  document.body.appendChild(el);
}
function resumeKey(slug, ch) {
  return `rc-audio:${slug}:${ch}`;
}
function readResume(slug, ch) {
  try {
    const v = JSON.parse(localStorage.getItem(resumeKey(slug, ch)) || "null");
    if (!v || typeof v !== "object") return null;
    const seg = Number(v.seg), t = Number(v.t);
    if (!Number.isFinite(seg) || seg < 0 || !Number.isFinite(t) || t < 0) return null;
    return { seg, t };
  } catch (e) {
    return null;
  }
}
function writeResume(slug, ch, seg, t) {
  try {
    localStorage.setItem(resumeKey(slug, ch), JSON.stringify({ seg, t }));
  } catch (e) {
  }
}
function mountChapterMedia(host, { slug, ch, media }) {
  const list = Array.isArray(media.audio) ? media.audio : [];
  const durs = list.map((a) => Number(a.dur) > 0 ? Number(a.dur) : 0);
  let total = durs.reduce((s, d) => s + d, 0);
  const hasBanner = !!media.banner;
  const hasAudio = list.length > 0;
  host.innerHTML = (hasBanner ? `<div class="chap-banner"><img class="banner-img" alt="">` : "") + (hasAudio ? playerHtml() : "") + (hasBanner ? `</div>` : "");
  const bannerImg = host.querySelector(".banner-img");
  if (bannerImg) bannerImg.src = media.banner;
  if (!hasAudio) {
    if (bannerImg) bannerImg.addEventListener("click", () => openLightbox(media.banner));
    return { dispose() {
    } };
  }
  const pm = host.querySelector(".pm");
  const pmPlay = pm.querySelector(".pm-play");
  const pmIco = pm.querySelector(".pm-ico");
  const ringFg = pm.querySelector(".pm-ring-fg");
  const pmToggle = pm.querySelector(".pm-toggle");
  const pmSeg = pm.querySelector(".pm-seg");
  const pmRange = pm.querySelector(".pm-range");
  const pmTime = pm.querySelector(".pm-time");
  ringFg.style.strokeDasharray = String(RING_C);
  const audio = new Audio();
  audio.preload = "metadata";
  audio.setAttribute("playsinline", "");
  let seg = 0, playing = false, expanded = !hasBanner, started = false, dragging = false, disposed = false;
  let pendingOffset = 0, idleTimer = 0, lastSave = 0;
  let playAttempt = 0;
  const saved = readResume(slug, ch);
  if (saved && saved.seg < list.length) {
    seg = saved.seg;
    pendingOffset = saved.t;
  }
  const resumable = !!(saved && saved.seg < list.length && (saved.seg > 0 || saved.t > 1));
  const durOf = (i) => durs[i] > 0 ? durs[i] : 0;
  const prefix = (i) => {
    let s = 0;
    for (let k = 0; k < i; k++) s += durOf(k);
    return s;
  };
  function position() {
    if (!audio.src) return prefix(seg) + Math.min(pendingOffset, durOf(seg));
    return prefix(seg) + Math.min(audio.currentTime || 0, durOf(seg));
  }
  function render() {
    const pos = position();
    const ratio = total > 0 ? Math.max(0, Math.min(1, pos / total)) : 0;
    if (pmIco) pmIco.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
    if (pmToggle) pmToggle.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
    if (pmSeg) pmSeg.textContent = resumable && !started && !playing ? `继续 ${seg + 1}/${list.length}` : `${seg + 1}/${list.length}`;
    if (pmTime) pmTime.textContent = `${mmss(pos)} / ${mmss(total)}`;
    if (pmRange) {
      pmRange.max = String(Math.max(0.1, total));
      if (!dragging) pmRange.value = String(Math.min(pos, Math.max(0.1, total)));
    }
    if (ringFg) ringFg.style.strokeDashoffset = String(RING_C * (1 - ratio));
    pm.classList.toggle("expanded", expanded);
  }
  function resetIdle() {
    clearTimeout(idleTimer);
    if (!hasBanner || !expanded || !playing) return;
    idleTimer = setTimeout(() => {
      expanded = false;
      render();
    }, IDLE_MS);
  }
  function saveNow() {
    if (!audio.src) return;
    writeResume(slug, ch, seg, Math.min(audio.currentTime || 0, durOf(seg) || audio.currentTime || 0));
  }
  function play() {
    const attempt = ++playAttempt;
    audio.play().catch(() => {
      if (disposed || attempt !== playAttempt) return;
      playing = false;
      render();
    });
  }
  audio.addEventListener("loadedmetadata", () => {
    if (!durs[seg] && Number.isFinite(audio.duration)) {
      durs[seg] = audio.duration;
      total = durs.reduce((s, d) => s + d, 0);
    }
    if (pendingOffset > 0) {
      try {
        audio.currentTime = pendingOffset;
      } catch (e) {
      }
    }
    pendingOffset = 0;
    render();
  });
  function loadSegment(i, offset, autoplay) {
    if (i < 0 || i >= list.length) return;
    playAttempt++;
    seg = i;
    pendingOffset = offset;
    audio.src = list[i].src;
    if (autoplay) play();
  }
  function atEnd() {
    return seg === list.length - 1 && audio.src && durOf(seg) > 0 && (audio.currentTime || 0) >= durOf(seg) - 0.4;
  }
  function toggle() {
    if (disposed) return;
    started = true;
    if (playing) {
      playAttempt++;
      audio.pause();
      playing = false;
      saveNow();
    } else {
      playing = true;
      if (!audio.src || audio.error) loadSegment(seg, pendingOffset, true);
      else if (atEnd()) loadSegment(0, 0, true);
      else play();
    }
    if (hasBanner) expanded = true;
    render();
    resetIdle();
  }
  function seekTo(overall) {
    overall = Math.max(0, Math.min(total, overall));
    let s = 0;
    while (s < list.length - 1 && overall >= prefix(s) + durOf(s) - 1e-3) s++;
    const off = Math.max(0, overall - prefix(s));
    if (!audio.src || s !== seg) loadSegment(s, off, playing);
    else {
      try {
        audio.currentTime = off;
      } catch (e) {
      }
      render();
    }
  }
  pmPlay.addEventListener("click", toggle);
  pmToggle.addEventListener("click", toggle);
  pmRange.addEventListener("pointerdown", () => {
    dragging = true;
    resetIdle();
  });
  pmRange.addEventListener("input", () => {
    dragging = true;
    if (pmTime) pmTime.textContent = `${mmss(Number(pmRange.value))} / ${mmss(total)}`;
  });
  const endDrag = () => {
    if (dragging) {
      dragging = false;
      seekTo(Number(pmRange.value));
      resetIdle();
    }
  };
  pmRange.addEventListener("change", endDrag);
  pmRange.addEventListener("pointerup", endDrag);
  audio.addEventListener("timeupdate", () => {
    if (!dragging) render();
    const now = Date.now();
    if (now - lastSave > 1500) {
      lastSave = now;
      saveNow();
    }
  });
  audio.addEventListener("play", () => {
    playing = true;
    render();
    resetIdle();
  });
  audio.addEventListener("pause", () => {
    playing = false;
    render();
  });
  audio.addEventListener("ended", () => {
    if (seg + 1 < list.length) loadSegment(seg + 1, 0, true);
    else {
      playing = false;
      saveNow();
      render();
    }
  });
  if (bannerImg) {
    bannerImg.addEventListener("click", () => {
      if (playing) {
        expanded = true;
        render();
        resetIdle();
      } else openLightbox(media.banner);
    });
  }
  const onHash = () => {
    if (!location.hash.startsWith("#/read/")) dispose();
  };
  function dispose() {
    if (disposed) return;
    disposed = true;
    clearTimeout(idleTimer);
    saveNow();
    window.removeEventListener("hashchange", onHash);
    try {
      audio.pause();
    } catch (e) {
    }
    try {
      audio.removeAttribute("src");
      audio.load();
    } catch (e) {
    }
  }
  window.addEventListener("hashchange", onHash);
  render();
  return { dispose };
}

// app/web/js/read-figures.js?v=v2
var SRC_RE = /^[\w-]+(?:\/[\w-]+)*\.(?:png|jpe?g|webp)$/i;
var isDim = (v) => Number.isInteger(v) && v > 0;
function placeFigures(images, nParas, base) {
  const slots = Array.from({ length: Math.max(0, nParas) + 1 }, () => []);
  if (!Array.isArray(images)) return slots;
  images.forEach((it, k) => {
    const ok = it && typeof it === "object" && Number.isInteger(it.after_p) && it.after_p >= -1 && it.after_p < nParas && typeof it.src === "string" && SRC_RE.test(it.src) && isDim(it.w) && isDim(it.h);
    if (!ok) {
      console.warn(`[正文插图] 清单第 ${k + 1} 项不合法（共 ${nParas} 段），已忽略`, it);
      return;
    }
    slots[it.after_p + 1].push({ src: `${base}/${it.src}`, w: it.w, h: it.h });
  });
  return slots;
}
function figuresHtml(slot) {
  return (slot || []).map((f) => `<figure class="read-fig"><img src="${esc(f.src)}" width="${f.w}" height="${f.h}" loading="lazy" alt=""></figure>`).join("");
}

// app/web/js/anno-locate.js?v=v2
function isThoughtAnno(anno) {
  if (anno.kind === "highlight" || anno.kind === "thought") return anno.kind === "thought";
  return !!String(anno.note || "").trim();
}
function countIn(para, s) {
  let n = 0;
  for (let j = para.indexOf(s); j >= 0; j = para.indexOf(s, j + s.length)) n++;
  return n;
}
function placeAnnos(annos, paras) {
  const out = [];
  for (const a of annos || []) {
    if (!a || !a.anchor || a.anchor_gone) continue;
    if (!Number.isInteger(a.p) || countIn(paras[a.p] || "", a.anchor) > (a.o || 0)) {
      out.push(a);
      continue;
    }
    const pi = paras.findIndex((p) => p.includes(a.anchor));
    if (pi >= 0) out.push({ ...a, p: pi, o: 0 });
  }
  return out;
}
function resolveParaMarks(para, annos, pi) {
  const marks = [];
  if (!para || !annos || !annos.length) return marks;
  let pos = 0;
  const counters = {};
  const hitAt = (a, ord) => a.p === void 0 || a.p === null || a.p === pi && ord === a.o;
  for (; ; ) {
    let best = null, bi = -1, hit = false;
    for (const a of annos) {
      if (!a.anchor) continue;
      const j = para.indexOf(a.anchor, pos);
      if (j < 0) continue;
      const h = hitAt(a, counters[a.id] || 0);
      if (bi < 0 || j < bi || j === bi && h && !hit) {
        best = a;
        bi = j;
        hit = h;
      }
    }
    if (!best) break;
    counters[best.id] = (counters[best.id] || 0) + 1;
    const end = bi + best.anchor.length;
    if (hit) {
      const who = best.who || "user";
      const color = (PEOPLE[who] || PEOPLE.user).color;
      const writers = [];
      if (isThoughtAnno(best)) writers.push("user");
      for (const r of best.replies || []) {
        if (r.actor && !writers.includes(r.actor)) writers.push(r.actor);
      }
      marks.push({ anno: best, id: best.id, start: bi, end, who, color, writers });
    }
    pos = end;
  }
  return marks;
}
function sliceMarks(marks, sliceStart, sliceEnd) {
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
      isTail: m.end > sliceStart && m.end <= sliceEnd
    });
  }
  return out;
}

// app/web/js/paper-paginate.js?v=v2
var PAGE_CHARS = 1100;
var PAPER_SERIF = '"Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", "SimSun", "PMingLiU", serif';
var FONT_PRESETS = {
  s: { fontSize: 13.5, lineHeight: 24 },
  m: { fontSize: 15, lineHeight: 27 },
  l: { fontSize: 17, lineHeight: 31 },
  xl: { fontSize: 19.5, lineHeight: 35 }
};
var NO_HEAD_PUNCT = /* @__PURE__ */ new Set([..."，。！？、；：）》」』】”’…—,.!?;:)"]);
var CACHE_LIMIT = 16;
var pageCache = /* @__PURE__ */ new Map();
function computeGrid(fontSizeKey, bodyWidth, bodyHeight) {
  const preset = FONT_PRESETS[fontSizeKey] || FONT_PRESETS.m;
  const lh = preset.lineHeight;
  const rows = Math.max(8, Math.floor(Math.max(lh * 8, bodyHeight) / lh));
  return {
    fontSizeKey: FONT_PRESETS[fontSizeKey] ? fontSizeKey : "m",
    fontSize: preset.fontSize,
    lineHeight: lh,
    rows,
    bodyWidth: Math.max(160, Math.floor(bodyWidth)),
    gridHeight: rows * lh
  };
}
function buildParaOffsets(paras) {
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
    legacyPages: Math.max(1, legacyPages + (bucket ? 1 : 0))
  };
}
function legacyPageToTargetChar(savedPage, paras) {
  const { totalChars, legacyPages } = buildParaOffsets(paras);
  if (!totalChars || !Number.isFinite(savedPage) || savedPage <= 0) return 0;
  const clamped = Math.min(legacyPages - 1, Math.max(0, Math.floor(savedPage)));
  return Math.min(totalChars - 1, Math.floor(clamped / legacyPages * totalChars));
}
function pageToLegacyProgress(pages, visibleEndIndex, paras) {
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
function createProgressGate() {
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
    reset() {
      lastKey = "";
    }
  };
}
function pageFirstAnchor(page) {
  if (!page || !Array.isArray(page.slots)) return { pi: 0, offset: 0 };
  for (const s of page.slots) {
    if (s.type === "para") return { pi: s.pi, offset: s.start };
  }
  return { pi: Math.max(0, page.firstPi || 0), offset: 0 };
}
function anchorToCharPos(anchor, paras) {
  if (!anchor || !paras.length) return 0;
  const { starts } = buildParaOffsets(paras);
  const pi = Math.min(paras.length - 1, Math.max(0, Number(anchor.pi) || 0));
  const off = Math.min(paras[pi].length, Math.max(0, Number(anchor.offset) || 0));
  return starts[pi] + off;
}
function findPageByChar(pages, charPos) {
  if (!pages.length) return 0;
  if (!Number.isFinite(charPos) || charPos <= 0) return 0;
  for (let i = 0; i < pages.length; i++) {
    const p = pages[i];
    if (p.charEnd > charPos || p.charStart <= charPos && charPos <= p.charEnd && p.hasText) {
      return i;
    }
  }
  return pages.length - 1;
}
function textFingerprint(paras) {
  let h = 2166136261 >>> 0;
  const list = Array.isArray(paras) ? paras : [];
  let total = 0;
  for (let i = 0; i < list.length; i++) {
    const s = String(list[i] || "");
    total += s.length;
    h ^= 10;
    h = Math.imul(h, 16777619) >>> 0;
    for (let j = 0; j < s.length; j++) {
      h ^= s.charCodeAt(j);
      h = Math.imul(h, 16777619) >>> 0;
    }
  }
  return `${list.length}:${total}:${h.toString(36)}`;
}
function figureRowSpan(fig, grid) {
  const w = Number(fig?.w) || 400;
  const h = Number(fig?.h) || 260;
  const drawW = Math.min(grid.bodyWidth * 0.9, w);
  const rawH = drawW * (h / Math.max(1, w));
  const maxH = Math.min(grid.lineHeight * 8, Math.floor(grid.gridHeight * 0.36));
  const clamped = Math.max(grid.lineHeight * 3, Math.min(rawH, maxH));
  return Math.max(3, Math.min(grid.rows - 2, Math.ceil(clamped / grid.lineHeight)));
}
function bannerRowSpan(grid) {
  const rawH = Math.min(grid.bodyWidth * 0.4, grid.lineHeight * 6);
  return Math.max(3, Math.min(grid.rows - 4, Math.ceil(rawH / grid.lineHeight)));
}
function buildChapterFlow({ chapterLabel: chapterLabel2, heading, paras, figs, banner, openerRows = 3, grid }) {
  const items = [];
  const { starts } = buildParaOffsets(paras);
  items.push({
    type: "opener",
    label: chapterLabel2 || "",
    heading: heading || "",
    rows: Math.max(3, Math.min(grid.rows - 2, openerRows)),
    charPos: 0
  });
  if (banner) {
    items.push({ type: "banner", src: banner, rows: bannerRowSpan(grid), charPos: 0 });
  }
  const slot0 = figs && figs[0] || [];
  for (const f of slot0) {
    items.push({ type: "figure", fig: f, rows: figureRowSpan(f, grid), charPos: 0 });
  }
  if (!paras.length) {
    items.push({ type: "empty", rows: 1, charPos: 0 });
    return items;
  }
  for (let i = 0; i < paras.length; i++) {
    items.push({ type: "para", pi: i, text: paras[i], charStart: starts[i] });
    const afterSlot = figs && figs[i + 1] || [];
    for (const f of afterSlot) {
      items.push({
        type: "figure",
        fig: f,
        rows: figureRowSpan(f, grid),
        charPos: starts[i] + paras[i].length
      });
    }
  }
  return items;
}
var GRAPHEME_SEG = typeof Intl !== "undefined" && typeof Intl.Segmenter === "function" ? new Intl.Segmenter(void 0, { granularity: "grapheme" }) : null;
function isGraphemeExtender(cp) {
  return cp === 65038 || cp === 65039 || cp === 8419 || cp >= 127995 && cp <= 127999 || cp >= 768 && cp <= 879 || cp >= 6832 && cp <= 6911 || cp >= 7616 && cp <= 7679 || cp >= 8400 && cp <= 8447 || cp >= 65056 && cp <= 65071;
}
function fallbackGraphemeBoundaries(text, start = 0) {
  const bounds = [start];
  const len = text.length;
  let i = start;
  while (i < len) {
    let cp = text.codePointAt(i);
    i += cp > 65535 ? 2 : 1;
    if (cp >= 127462 && cp <= 127487 && i < len) {
      const nextCp = text.codePointAt(i);
      if (nextCp >= 127462 && nextCp <= 127487) i += 2;
    }
    while (i < len) {
      const nextCp = text.codePointAt(i);
      if (nextCp === 8205) {
        i += 1;
        if (i < len) {
          const joined = text.codePointAt(i);
          i += joined > 65535 ? 2 : 1;
        }
      } else if (isGraphemeExtender(nextCp)) {
        i += nextCp > 65535 ? 2 : 1;
      } else {
        break;
      }
    }
    bounds.push(i);
  }
  return bounds;
}
function graphemeBoundaries(text, start = 0) {
  if (start >= text.length) return [text.length];
  if (!GRAPHEME_SEG) return fallbackGraphemeBoundaries(text, start);
  const sub = start === 0 ? text : text.slice(start);
  const bounds = [start];
  for (const seg of GRAPHEME_SEG.segment(sub)) {
    bounds.push(start + seg.index + seg.segment.length);
  }
  return bounds;
}
function findBestCut(text, start, remRows, isCont, measureLines) {
  const bounds = graphemeBoundaries(text, start);
  if (bounds.length <= 2) return bounds[bounds.length - 1];
  let lo = 1;
  let hi = bounds.length - 1;
  let bestIdx = 1;
  while (lo <= hi) {
    const mid = lo + hi >> 1;
    const lines = measureLines(text.slice(start, bounds[mid]), isCont);
    if (lines <= remRows) {
      bestIdx = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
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
    hasText: false
  };
}
function finalizePage(pg, prevEndChar) {
  if (pg.charStart === null) {
    pg.charStart = prevEndChar;
    pg.charEnd = prevEndChar;
  }
  return pg;
}
function createPaginationStepper({ flow, grid, measureLines }) {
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
    if (rem <= 0) {
      flushPage();
      return true;
    }
    const text = item.text;
    const isCont = paraCursor > 0;
    const restText = paraCursor === 0 ? text : text.slice(paraCursor);
    const totalLines = Math.max(1, measureLines(restText, isCont));
    if (totalLines <= rem) {
      const segStart2 = item.charStart + paraCursor;
      const segEnd2 = item.charStart + text.length;
      cur.slots.push({
        type: "para",
        pi: item.pi,
        start: paraCursor,
        end: text.length,
        cont: isCont,
        rows: totalLines
      });
      cur.usedRows += totalLines;
      if (cur.charStart === null) cur.charStart = segStart2;
      cur.charEnd = Math.max(cur.charEnd, segEnd2);
      if (cur.firstPi === null) cur.firstPi = item.pi;
      cur.lastPi = item.pi;
      cur.hasText = true;
      itemIdx++;
      paraCursor = 0;
      if (cur.usedRows >= grid.rows) flushPage();
      return true;
    }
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
      rows: used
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
    getPendingCharEnd: () => cur.slots.length ? cur.charEnd : prevEndChar
  };
}
function makeCacheKey({
  slug,
  ch,
  grid,
  paras,
  banner = null,
  figs = null,
  computedFontFamily = "",
  computedLineHeight = ""
}) {
  const textFp = paras ? textFingerprint(paras) : "";
  const figSig = figs ? figs.map((s, i) => s && s.length ? `${i}:${s.map((f) => `${f.src || ""}@${f.w}x${f.h}`).join(",")}` : "").filter(Boolean).join(";") : "";
  const mediaSig = `${banner || ""}|${figSig}`;
  const fontSig = `${computedFontFamily || PAPER_SERIF}|${computedLineHeight || `${grid.lineHeight}px`}`;
  return `${slug}|${ch}|${grid.fontSizeKey}|${grid.bodyWidth}|${grid.rows}|${textFp}|${mediaSig}|${fontSig}`;
}
function getCachedPages(key) {
  if (!pageCache.has(key)) return null;
  const val = pageCache.get(key);
  pageCache.delete(key);
  pageCache.set(key, val);
  return val;
}
function setCachedPages(key, pages) {
  if (pageCache.has(key)) pageCache.delete(key);
  pageCache.set(key, pages);
  if (pageCache.size > CACHE_LIMIT) {
    const oldest = pageCache.keys().next().value;
    pageCache.delete(oldest);
  }
}
function scheduleIdle(fn) {
  if (typeof requestIdleCallback === "function") {
    const id2 = requestIdleCallback(() => fn(), { timeout: 50 });
    return () => cancelIdleCallback(id2);
  }
  const id = setTimeout(fn, 0);
  return () => clearTimeout(id);
}
function paginateIncremental({
  cacheKey,
  flow,
  grid,
  measureLines,
  targetChar = 0,
  bufferPages = 2,
  sliceMs = 10,
  onReady,
  onProgress,
  onDone
}) {
  const cached = cacheKey ? getCachedPages(cacheKey) : null;
  if (cached) {
    const targetIdx = findPageByChar(cached, targetChar);
    if (onReady) onReady(cached, targetIdx, true);
    if (onDone) onDone(cached);
    return { cancel() {
    } };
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
      if (cancelNext) {
        cancelNext();
        cancelNext = null;
      }
    }
  };
}
function landingIndex(dir, desktop, pageCount) {
  if (dir !== "prev" || pageCount <= 0) return 0;
  const last = pageCount - 1;
  return desktop ? last - last % 2 : last;
}
function neighborUsable(nb, dir, desktop, grid) {
  if (!nb || nb.failed || !nb.ready || nb.grid !== grid) return false;
  const n = Array.isArray(nb.pages) ? nb.pages.length : 0;
  if (!n) return false;
  if (dir === "prev") return !!nb.complete;
  return desktop ? n >= 2 || !!nb.complete : true;
}
function prefetchWanted({ curIdx, pageCount, complete, desktop, ch, chapterCount }) {
  const tail = desktop ? 4 : 3;
  return {
    next: ch + 1 < chapterCount && !!complete && pageCount > 0 && curIdx >= pageCount - tail,
    prev: ch > 0 && pageCount > 0 && curIdx <= 1
  };
}
function readHash(slug, ch) {
  return `#/read/${encodeURIComponent(slug)}/${ch}`;
}
function createDomMeasurer(grid) {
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
    "margin:0"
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

// app/web/js/flip-sound.js?v=v2
var ctx = null;
var noiseBuf = null;
var unlockBound = false;
var customUrl = "";
var customBuf = null;
var customLoading = null;
function setFlipSoundFile(url) {
  customUrl = String(url || "").trim();
  customBuf = null;
  customLoading = null;
  if (ctx && customUrl) loadCustom();
}
function loadCustom() {
  if (!ctx || !customUrl || customBuf || customLoading) return;
  const url = customUrl;
  customLoading = fetch(url).then((r) => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.arrayBuffer();
  }).then((data) => new Promise((resolve, reject) => {
    const p = ctx.decodeAudioData(data, resolve, reject);
    if (p && typeof p.then === "function") p.then(resolve, reject);
  })).then((buf) => {
    if (url === customUrl) customBuf = buf;
  }).catch((err) => {
    if (url === customUrl) console.warn(`[纸书模式] 翻页音效 ${url} 载入失败，改用合成声：`, err);
  });
}
function createContext() {
  if (ctx) return ctx;
  const AC = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
  if (!AC) return null;
  try {
    ctx = new AC();
  } catch (e) {
    ctx = null;
  }
  return ctx;
}
function getNoise(ac) {
  if (noiseBuf && noiseBuf.sampleRate === ac.sampleRate) return noiseBuf;
  const len = Math.floor(ac.sampleRate * 0.3);
  noiseBuf = ac.createBuffer(1, len, ac.sampleRate);
  const data = noiseBuf.getChannelData(0);
  let last = 0;
  for (let i = 0; i < len; i++) {
    const white = Math.random() * 2 - 1;
    last = 0.82 * last + 0.18 * white;
    data[i] = last * 2.4 + white * 0.25;
  }
  return noiseBuf;
}
function onFirstGesture() {
  const ac = createContext();
  if (ac && ac.state === "suspended") ac.resume().catch(() => {
  });
  loadCustom();
  document.removeEventListener("pointerdown", onFirstGesture, true);
  document.removeEventListener("keydown", onFirstGesture, true);
  unlockBound = false;
}
function armFlipSound() {
  if (ctx || unlockBound || typeof document === "undefined") return;
  unlockBound = true;
  document.addEventListener("pointerdown", onFirstGesture, { capture: true, passive: true });
  document.addEventListener("keydown", onFirstGesture, { capture: true });
}
function playFlipSound({ volume = 0.55 } = {}) {
  if (!ctx) return;
  try {
    if (ctx.state === "suspended") ctx.resume().catch(() => {
    });
    if (customBuf) {
      const src2 = ctx.createBufferSource();
      src2.buffer = customBuf;
      const gain2 = ctx.createGain();
      gain2.gain.value = Math.min(1, volume / 0.55);
      src2.connect(gain2).connect(ctx.destination);
      src2.start();
      return;
    }
    const t0 = ctx.currentTime + 5e-3;
    const dur = 0.2 + Math.random() * 0.04;
    const src = ctx.createBufferSource();
    src.buffer = getNoise(ctx);
    src.playbackRate.value = 0.92 + Math.random() * 0.16;
    const band = ctx.createBiquadFilter();
    band.type = "bandpass";
    band.Q.value = 0.9;
    band.frequency.setValueAtTime(4200, t0);
    band.frequency.exponentialRampToValueAtTime(700, t0 + dur);
    const high = ctx.createBiquadFilter();
    high.type = "highpass";
    high.frequency.value = 260;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(1e-4, t0);
    gain.gain.exponentialRampToValueAtTime(volume, t0 + 0.018);
    gain.gain.setValueAtTime(volume * 0.85, t0 + dur * 0.35);
    gain.gain.exponentialRampToValueAtTime(1e-4, t0 + dur);
    src.connect(band).connect(high).connect(gain).connect(ctx.destination);
    src.start(t0, Math.random() * 0.05, dur + 0.02);
    const tap = ctx.createBufferSource();
    tap.buffer = getNoise(ctx);
    const low = ctx.createBiquadFilter();
    low.type = "lowpass";
    low.frequency.value = 420;
    const tapGain = ctx.createGain();
    const t1 = t0 + dur * 0.72;
    tapGain.gain.setValueAtTime(1e-4, t1);
    tapGain.gain.exponentialRampToValueAtTime(volume * 0.5, t1 + 8e-3);
    tapGain.gain.exponentialRampToValueAtTime(1e-4, t1 + 0.06);
    tap.connect(low).connect(tapGain).connect(ctx.destination);
    tap.start(t1, 0.1, 0.07);
  } catch (e) {
  }
}

// app/web/js/paper-curl.js?v=v2
function clipRectByHalfPlane(w, h, mx, my, nx, ny) {
  const rect = [[0, 0], [w, 0], [w, h], [0, h]];
  const out = [];
  for (let i = 0; i < rect.length; i++) {
    const a = rect[i], b = rect[(i + 1) % rect.length];
    const da = (a[0] - mx) * nx + (a[1] - my) * ny;
    const db = (b[0] - mx) * nx + (b[1] - my) * ny;
    if (da >= 0) out.push(a);
    if (da >= 0 && db < 0 || da < 0 && db >= 0) {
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
function drawMobileCurl(els, W, H, fx, fy, startY, night) {
  const { front: mCurlFront, backPlane: mCurlBackPlane, underShadow: mCurlUnderShadow, frontEdge: mCurlFrontEdge, backShade: mCurlBackShade } = els;
  const clampedX = Math.max(0, Math.min(W, fx));
  const t = (W - clampedX) / W;
  let px = W - 2 * W * (0.52 * t + 0.48 * t * t);
  const lift = Math.max(0, (startY - fy) * 0.72) + Math.sin(Math.min(1, t) * Math.PI) * 34;
  let py = H - Math.max(8 * Math.min(1, t * 4), Math.min(H * 0.44, lift));
  const maxDiag = Math.hypot(W, H) - 1;
  const dTop = Math.hypot(px, py);
  if (dTop > maxDiag) {
    const k = maxDiag / dTop;
    px *= k;
    py *= k;
  }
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
  const frontAlpha = (night ? 0.24 : 0.1) * s;
  mCurlFrontEdge.style.opacity = "1";
  mCurlFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1200px)`;
  mCurlFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "48,34,18"},${frontAlpha.toFixed(3)}) 0px, transparent 16px)`;
  const curlDepth = Math.max(26, Math.min(145, len * 0.48));
  mCurlBackShade.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1200px)`;
  mCurlBackShade.style.background = !night ? `linear-gradient(90deg, rgba(48,36,20,${(0.24 * s + 0.05).toFixed(3)}) 0px, rgba(255,253,246,${(0.46 * s + 0.08).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(255,252,244,${(0.16 * s).toFixed(3)}) ${Math.round(curlDepth * 0.62)}px, rgba(58,42,22,${(0.12 * s).toFixed(3)}) ${Math.round(curlDepth)}px, rgba(58,42,22,${(0.05 * s).toFixed(3)}) 100%)` : `linear-gradient(90deg, rgba(0,0,0,${(0.44 * s + 0.08).toFixed(3)}) 0px, rgba(242,232,212,${(0.1 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.3)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.64)}px, rgba(0,0,0,${(0.22 * s).toFixed(3)}) ${Math.round(curlDepth)}px, rgba(0,0,0,${(0.12 * s).toFixed(3)}) 100%)`;
  return t;
}
function drawSpreadCurl(els, dir, SP_W, SP_H, fx, fy, startY, night) {
  const { front: dFront, backPlane: dBackPlane, underShadow: dUnderShadow, frontEdge: dFrontEdge, backShade: dBackShade } = els;
  const SPREAD_W = SP_W * 2;
  const clampedX = Math.max(0, Math.min(SPREAD_W, fx));
  if (dir === "next") {
    const u2 = (SPREAD_W - clampedX) / SPREAD_W;
    let px2 = clampedX - SP_W;
    const lift2 = Math.max(0, (startY - fy) * 0.65) + Math.sin(u2 * Math.PI) * 42;
    let py2 = SP_H - Math.max(6 * Math.min(1, u2 * 5), Math.min(SP_H * 0.42, lift2));
    const dBot2 = Math.hypot(px2, py2 - SP_H);
    if (dBot2 > SP_W - 0.5) {
      const k = (SP_W - 0.5) / dBot2;
      px2 *= k;
      py2 = SP_H + (py2 - SP_H) * k;
    }
    const maxDiag2 = Math.hypot(SP_W, SP_H) - 1;
    const dTop2 = Math.hypot(px2, py2);
    if (dTop2 > maxDiag2) {
      const k = maxDiag2 / dTop2;
      px2 *= k;
      py2 *= k;
    }
    if (py2 > SP_H - 0.5) py2 = SP_H - 0.5;
    if (px2 > SP_W - 1.5) px2 = SP_W - 1.5;
    const vx2 = px2 - SP_W, vy2 = py2 - SP_H, len2 = Math.hypot(vx2, vy2);
    if (len2 < 1.5) {
      dFront.style.clipPath = "none";
      dBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
      dUnderShadow.style.opacity = "0";
      dFrontEdge.style.opacity = "0";
      return u2;
    }
    const nx2 = vx2 / len2, ny2 = vy2 / len2, mx2 = (SP_W + px2) * 0.5, my2 = (SP_H + py2) * 0.5;
    dFront.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, mx2, my2, nx2, ny2));
    dBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, SP_W - mx2, my2, nx2, -ny2));
    const r112 = 1 - 2 * nx2 * nx2, r122 = -2 * nx2 * ny2, r212 = r122, r222 = 1 - 2 * ny2 * ny2;
    const dot2 = mx2 * nx2 + my2 * ny2, rx2 = 2 * dot2 * nx2, ry2 = 2 * dot2 * ny2;
    dBackPlane.style.transform = `matrix(${(-r112).toFixed(6)},${(-r212).toFixed(6)},${r122.toFixed(6)},${r222.toFixed(6)},${(SP_W + r112 * SP_W + rx2).toFixed(2)},${(r212 * SP_W + ry2).toFixed(2)})`;
    const gmx = SP_W + mx2, gmy = my2;
    const angleDeg2 = Math.atan2(-ny2, -nx2) * 180 / Math.PI;
    const s2 = Math.sin(Math.max(0, Math.min(1, u2)) * Math.PI);
    const castW2 = Math.round(36 + 38 * s2);
    const underAlpha2 = (night ? 0.64 : 0.38) * Math.min(1, s2 * 1.45);
    dUnderShadow.style.opacity = "1";
    dUnderShadow.style.transform = `translate(${gmx.toFixed(1)}px,${gmy.toFixed(1)}px) rotate(${angleDeg2.toFixed(2)}deg) translate(0px,-1100px)`;
    dUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "34,24,12"},${underAlpha2.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "34,24,12"},${(underAlpha2 * 0.44).toFixed(3)}) ${Math.round(castW2 * 0.44)}px, transparent ${castW2}px)`;
    const frontAlpha2 = (night ? 0.24 : 0.11) * s2;
    dFrontEdge.style.opacity = "1";
    dFrontEdge.style.transform = `translate(${mx2.toFixed(1)}px,${my2.toFixed(1)}px) rotate(${(angleDeg2 + 180).toFixed(2)}deg) translate(0px,-1100px)`;
    dFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "44,32,16"},${frontAlpha2.toFixed(3)}) 0px, transparent 18px)`;
    const bAngle2 = Math.atan2(-ny2, nx2) * 180 / Math.PI;
    const curlDepth2 = Math.max(30, Math.min(155, len2 * 0.44));
    dBackShade.style.transform = `translate(${(SP_W - mx2).toFixed(1)}px,${my2.toFixed(1)}px) rotate(${bAngle2.toFixed(2)}deg) translate(0px,-1100px)`;
    dBackShade.style.background = !night ? `linear-gradient(90deg, rgba(46,34,18,${(0.24 * s2 + 0.04).toFixed(3)}) 0px, rgba(255,253,246,${(0.42 * s2 + 0.06).toFixed(3)}) ${Math.round(curlDepth2 * 0.26)}px, rgba(255,252,244,${(0.14 * s2).toFixed(3)}) ${Math.round(curlDepth2 * 0.6)}px, rgba(56,42,22,${(0.11 * s2).toFixed(3)}) ${Math.round(curlDepth2)}px, transparent ${Math.round(curlDepth2 * 1.45)}px)` : `linear-gradient(90deg, rgba(0,0,0,${(0.42 * s2 + 0.06).toFixed(3)}) 0px, rgba(242,232,212,${(0.09 * s2 + 0.02).toFixed(3)}) ${Math.round(curlDepth2 * 0.28)}px, rgba(242,232,212,${(0.03 * s2).toFixed(3)}) ${Math.round(curlDepth2 * 0.6)}px, rgba(0,0,0,${(0.2 * s2).toFixed(3)}) ${Math.round(curlDepth2)}px, transparent ${Math.round(curlDepth2 * 1.45)}px)`;
    return u2;
  }
  const u = clampedX / SPREAD_W;
  let px = clampedX;
  const lift = Math.max(0, (startY - fy) * 0.65) + Math.sin(u * Math.PI) * 42;
  let py = SP_H - Math.max(6 * Math.min(1, u * 5), Math.min(SP_H * 0.42, lift));
  const dBot = Math.hypot(px - SP_W, py - SP_H);
  if (dBot > SP_W - 0.5) {
    const k = (SP_W - 0.5) / dBot;
    px = SP_W + (px - SP_W) * k;
    py = SP_H + (py - SP_H) * k;
  }
  const maxDiag = Math.hypot(SP_W, SP_H) - 1;
  const dTop = Math.hypot(px - SP_W, py);
  if (dTop > maxDiag) {
    const k = maxDiag / dTop;
    px = SP_W + (px - SP_W) * k;
    py *= k;
  }
  if (py > SP_H - 0.5) py = SP_H - 0.5;
  if (px < 1.5) px = 1.5;
  const vx = px, vy = py - SP_H, len = Math.hypot(vx, vy);
  if (len < 1.5) {
    dFront.style.clipPath = "none";
    dBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
    dUnderShadow.style.opacity = "0";
    dFrontEdge.style.opacity = "0";
    return u;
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
  dBackShade.style.background = !night ? `linear-gradient(90deg, rgba(46,34,18,${(0.24 * s + 0.04).toFixed(3)}) 0px, rgba(255,253,246,${(0.42 * s + 0.06).toFixed(3)}) ${Math.round(curlDepth * 0.26)}px, rgba(255,252,244,${(0.14 * s).toFixed(3)}) ${Math.round(curlDepth * 0.6)}px, rgba(56,42,22,${(0.11 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)` : `linear-gradient(90deg, rgba(0,0,0,${(0.42 * s + 0.06).toFixed(3)}) 0px, rgba(242,232,212,${(0.09 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.6)}px, rgba(0,0,0,${(0.2 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`;
  return u;
}

// app/web/js/paper-neighbors.js?v=v2
function createNeighborStore({ slug, chapterCount, loadChapter, headRightOf, isAlive }) {
  const slots = { next: null, prev: null };
  const dataCache = /* @__PURE__ */ new Map();
  function remember2(ch, data) {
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
    if (nb.paginator) {
      nb.paginator.cancel();
      nb.paginator = null;
    }
    if (nb.measurer) {
      nb.measurer.dispose();
      nb.measurer = null;
    }
  }
  function drop() {
    dispose(slots.next);
    slots.next = null;
    dispose(slots.prev);
    slots.prev = null;
  }
  const alive = (nb) => isAlive() && !nb.dead && slots[nb.dir] === nb;
  function paginate(nb, grid) {
    nb.measurer = createDomMeasurer(grid);
    const openerRows = nb.measurer.measureOpenerRows(nb.chapLabel, nb.heading);
    const banner = nb.media && nb.media.banner ? nb.media.banner : null;
    const flow = buildChapterFlow({
      chapterLabel: nb.chapLabel,
      heading: nb.heading,
      paras: nb.paras,
      figs: nb.figs,
      banner,
      openerRows,
      grid
    });
    const cacheKey = makeCacheKey({
      slug,
      ch: nb.ch,
      grid,
      paras: nb.paras,
      banner,
      figs: nb.figs,
      computedFontFamily: nb.measurer.computedFontFamily,
      computedLineHeight: nb.measurer.computedLineHeight
    });
    nb.paginator = paginateIncremental({
      cacheKey,
      flow,
      grid,
      measureLines: nb.measurer.measureLines,
      targetChar: nb.dir === "prev" ? Number.MAX_SAFE_INTEGER : 0,
      // 往前翻要末页：整章排完才 ready
      bufferPages: 1,
      sliceMs: 8,
      onReady(snap, _idx, isDone) {
        if (!alive(nb)) return;
        nb.pages = snap;
        nb.complete = isDone;
        nb.ready = true;
      },
      onProgress(snap) {
        if (alive(nb)) nb.pages = snap;
      },
      onDone(full) {
        if (nb.measurer) {
          nb.measurer.dispose();
          nb.measurer = null;
        }
        nb.paginator = null;
        if (!alive(nb)) return;
        nb.pages = full;
        nb.complete = true;
        nb.ready = true;
      }
    });
  }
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
        paras: data.paras,
        figs: data.figs,
        media: data.media || null,
        mediaP: data.mediaP,
        heading: data.heading,
        chapLabel: data.chapLabel,
        headR: headRightOf(data.heading, data.chapLabel)
      });
      try {
        paginate(nb, grid);
      } catch (err) {
        nb.failed = true;
        console.warn(`[纸书模式] 第 ${target + 1} 章预分页失败，到章界时退回整页跳转：`, err);
      }
    }).catch((err) => {
      nb.failed = true;
      console.warn(`[纸书模式] 第 ${target + 1} 章预取失败，到章界时退回整页跳转：`, err && err.message ? err.message : err);
    });
    return nb;
  }
  function ready(dir, desktop, grid) {
    const nb = slots[dir];
    return neighborUsable(nb, dir, desktop, grid) ? nb : null;
  }
  function isCurrent(nb) {
    return !!nb && !nb.dead && slots[nb.dir] === nb;
  }
  function adopt(nb) {
    slots[nb.dir] = null;
    drop();
    if (nb.paginator) {
      nb.paginator.cancel();
      nb.paginator = null;
    }
    if (nb.measurer) {
      nb.measurer.dispose();
      nb.measurer = null;
    }
    return nb;
  }
  return { remember: remember2, ensure, ready, isCurrent, adopt, drop };
}

// app/web/js/paper-marks.js?v=v2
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
    out += `<mark class="hl" data-id="${esc(m.id)}" style="--hl:${tint(m.color, 0.22)};--hl-flash:${tint(m.color, 0.4)}">${chunk}</mark>`;
    if (m.isTail && m.writers.length) out += slashMarkHtml(m.id, m.writers);
    pos = m.localEnd;
  }
  if (pos < slice.length) out += esc(slice.slice(pos));
  return out;
}

// app/web/js/paper-reader.js?v=v2
var SESSION_CHAR_LIMIT = 32;
var sessionCharMap = /* @__PURE__ */ new Map();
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
function playFlipSound2() {
  if (getSettings().flipSound === "off") return;
  playFlipSound();
}
async function waitForFonts(ms = 1500) {
  if (!document.fonts || !document.fonts.ready) return;
  let t = 0;
  try {
    await Promise.race([
      document.fonts.ready,
      new Promise((resolve) => {
        t = setTimeout(resolve, ms);
      })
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
function mountPaperReader({
  root: root2,
  slug,
  ch,
  book: book2,
  paras,
  figs,
  mediaP,
  query,
  heading,
  chapLabel,
  initialAnchor,
  goChapter: goChapter2,
  onSaveProgress,
  onOpenSettings,
  onOpenToc,
  onOpenPanelSheet,
  onFallback,
  loadChapter,
  onChapterChange
}) {
  let disposed = false;
  let failed = false;
  let pages = [];
  let paginationComplete = false;
  let curPageIdx = 0;
  let grid = null;
  let paginateGen = 0;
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
  let paraMarksCache = /* @__PURE__ */ new Map();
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
  const headRightOf = (h, label) => h === book2.title ? label : h;
  let rightHeadTitle = headRightOf(heading, chapLabel);
  const nbStore = createNeighborStore({
    slug,
    chapterCount: book2.chapters.length,
    loadChapter,
    headRightOf,
    isAlive: () => !disposed && !failed
  });
  nbStore.remember(ch, { paras, figs, media: null, mediaP, heading, chapLabel });
  const legend = `<span class="legend">${legendHtml()}</span>`;
  const tocLis = book2.chapters.map((t, i) => `<li class="${i === ch ? "cur" : ""}" data-ch="${i}"><span><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(stripChapterNo(t))}</span>${chapterDateLabel(book2, i) ? `<span class="d">${esc(chapterDateLabel(book2, i))}</span>` : ""}</li>`).join("");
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
    const map = /* @__PURE__ */ new Map();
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
  function curSrc() {
    return { ch, paras, pages, marks: paraMarksCache, headR: rightHeadTitle, complete: paginationComplete };
  }
  function nbSrc(nb) {
    if (!nb.marks) nb.marks = marksFor(nb.ch, nb.paras);
    return { ch: nb.ch, paras: nb.paras, pages: nb.pages, marks: nb.marks, headR: nb.headR, complete: nb.complete };
  }
  root2.innerHTML = `
    <div class="paper-root">
      <!-- 手机端：单页纸书 + 跟手卷页 + 两层悬浮 HUD -->
      <div class="paper-mobile-shell" id="paperMobile">
        <div class="paper-sheen"></div>
        <div class="paper-book" id="paperBook">
          <div class="folio-head"><span id="mHeadL">${esc(book2.title)}</span><span id="mHeadR">${esc(rightHeadTitle)}</span></div>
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
          <div class="desk-author">${book2.author ? esc(book2.author) + " 著" : "导入的书"}</div>
          <div class="desk-book-title"><a href="#/book/${encodeURIComponent(slug)}">${esc(book2.title)}</a></div>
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
  const paperRoot = root2.querySelector(".paper-root");
  const mobileEl = root2.querySelector("#paperMobile");
  const paperBookEl = root2.querySelector("#paperBook");
  const mViewport = root2.querySelector("#mViewport");
  const mSheet = root2.querySelector("#mSheet");
  const mFoot = root2.querySelector("#mFoot");
  const mHudInd = root2.querySelector("#mHudInd");
  const mBtnPrev = root2.querySelector("#mBtnPrev");
  const mBtnNext = root2.querySelector("#mBtnNext");
  const mHudTabs = root2.querySelector("#mHudTabs");
  const mAudioSlot = root2.querySelector("#mAudioSlot");
  const desktopEl = root2.querySelector("#paperDesktop");
  const dSpreadBook = root2.querySelector("#dSpreadBook");
  const dLeft = root2.querySelector("#dLeft");
  const dRight = root2.querySelector("#dRight");
  const dToc = root2.querySelector("#dToc");
  const dStatLine = root2.querySelector("#dStatLine");
  const dHintText = root2.querySelector("#dHintText");
  const dBtnPrev = root2.querySelector("#dBtnPrev");
  const dBtnNext = root2.querySelector("#dBtnNext");
  let dPanelHost = root2.querySelector("#dPanelHost");
  const dAudioSlot = root2.querySelector("#dAudioSlot");
  const dBtnTheme = root2.querySelector("#dBtnTheme");
  const dBtnSound = root2.querySelector("#dBtnSound");
  const popEl = root2.querySelector("#paperPop");
  attachScrollReveal(dToc);
  function buildGhostHtml(pg, src = curSrc()) {
    if (!pg || !pg.slots) return "";
    return pg.slots.map((s) => {
      if (s.type === "para") return `<p class="${s.cont ? "cont" : ""}">${esc(src.paras[s.pi].slice(s.start, s.end))}</p>`;
      return `<div style="height:${(s.rows || 1) * grid.lineHeight}px"></div>`;
    }).join("");
  }
  function buildPageInnerHtml(pg, ghostPg, src = curSrc()) {
    if (!pg) {
      const hasNext = src.ch + 1 < book2.chapters.length;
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
    const ghostIdx = side === "left" ? pgIdx - 1 : pgIdx + 1;
    const ghostPg = ghostIdx >= 0 && ghostIdx < pgs.length ? pgs[ghostIdx] : null;
    const el = document.createElement("div");
    el.className = "sp-page";
    const headHtml = side === "left" ? `<span>${esc(book2.title)}</span><span></span>` : `<span></span><span>${esc(src.headR)}</span>`;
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
    const safeProg = !paginationComplete && prog.isLast ? { page: Math.max(0, prog.page - 1), ratio: Math.min(0.95, prog.ratio), isLast: false } : prog;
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
      dBtnNext.disabled = curPageIdx + 2 >= pages.length && ch + 1 >= book2.chapters.length;
    } else {
      const lbl = `${curPageIdx + 1} / ${totalLabel()}`;
      mFoot.textContent = lbl;
      mHudInd.textContent = `第 ${lbl} 页`;
      mBtnPrev.disabled = curPageIdx === 0 && ch === 0;
      mBtnNext.disabled = curPageIdx >= pages.length - 1 && ch + 1 >= book2.chapters.length;
    }
  }
  function renderCurrentView(animate = false, commitProgress = true) {
    if (failed || disposed || !pages.length || !grid) return;
    try {
      const desk = isDesktop();
      if (desk) {
        curPageIdx = Math.max(0, Math.min(pages.length - 1, curPageIdx));
        curPageIdx = curPageIdx - curPageIdx % 2;
        dLeft.innerHTML = "";
        dRight.innerHTML = "";
        dLeft.appendChild(buildSpreadPageNode(curPageIdx, "left"));
        dRight.appendChild(buildSpreadPageNode(curPageIdx + 1, "right"));
        requestAnimationFrame(() => syncFigMasksIn(dSpreadBook, ".spread-half"));
      } else {
        curPageIdx = Math.max(0, Math.min(pages.length - 1, curPageIdx));
        const pg = pages[curPageIdx];
        const ghostPg = curPageIdx + 1 < pages.length ? pages[curPageIdx + 1] : curPageIdx > 0 ? pages[curPageIdx - 1] : null;
        mSheet.classList.remove("fade-in");
        mSheet.innerHTML = buildPageInnerHtml(pg, ghostPg);
        if (animate) {
          void mSheet.offsetWidth;
          mSheet.classList.add("fade-in");
        }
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
    if (targetCh !== ch) {
      goChapter2(targetCh, id);
      return true;
    }
    const charPos = findAnnoCharPos(id);
    if (charPos < 0) return false;
    pendingFlashId = id;
    if (!pages.length || !paginationComplete && pages[pages.length - 1].charEnd <= charPos) {
      pendingJumpChar = charPos;
      return true;
    }
    pendingJumpChar = null;
    const idx = findPageByChar(pages, charPos);
    curPageIdx = isDesktop() ? idx - idx % 2 : idx;
    renderCurrentView(true, true);
    return true;
  }
  function stepPrevChapter() {
    if (ch > 0) {
      playFlipSound2();
      goChapter2(ch - 1, null, { end: true });
      return true;
    }
    toast("已经是第一章了");
    return false;
  }
  function stepNextChapter() {
    if (ch + 1 < book2.chapters.length) {
      playFlipSound2();
      goChapter2(ch + 1);
      return true;
    }
    toast("已经是最后一章了");
    return false;
  }
  function maybePrefetch() {
    if (disposed || failed || !grid || !pages.length) return;
    const want = prefetchWanted({
      curIdx: curPageIdx,
      pageCount: pages.length,
      complete: paginationComplete,
      desktop: isDesktop(),
      ch,
      chapterCount: book2.chapters.length
    });
    if (want.next) nbStore.ensure("next", ch, grid);
    if (want.prev) nbStore.ensure("prev", ch, grid);
  }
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
    if (curLi && dToc.clientHeight) {
      const top = curLi.offsetTop - dToc.offsetTop;
      if (top < dToc.scrollTop || top + curLi.offsetHeight > dToc.scrollTop + dToc.clientHeight) {
        dToc.scrollTop = Math.max(0, top - dToc.clientHeight / 3);
      }
    }
  }
  function switchChapter(nb, landIdx) {
    if (disposed || failed) return;
    const dir = nb.dir;
    if (!nbStore.isCurrent(nb) || !nb.pages.length) {
      if (dir === "next") stepNextChapter();
      else stepPrevChapter();
      return;
    }
    try {
      paginateGen++;
      if (activePaginator) {
        activePaginator.cancel();
        activePaginator = null;
      }
      if (measurer) {
        measurer.dispose();
        measurer = null;
      }
      if (audioMount) {
        audioMount.dispose();
        audioMount = null;
      }
      mAudioSlot.innerHTML = "";
      mAudioSlot.hidden = true;
      dAudioSlot.innerHTML = "";
      dAudioSlot.hidden = true;
      popEl.hidden = true;
      pendingSel = null;
      nbStore.remember(ch, { paras, figs, media: mediaData, mediaP, heading, chapLabel });
      nbStore.adopt(nb);
      ch = nb.ch;
      paras = nb.paras;
      figs = nb.figs;
      mediaP = nb.mediaP;
      heading = nb.heading;
      chapLabel = nb.chapLabel;
      rightHeadTitle = nb.headR;
      mediaData = nb.media || null;
      pages = nb.pages;
      paginationComplete = !!nb.complete;
      curPageIdx = Math.max(0, Math.min(pages.length - 1, landIdx));
      if (isDesktop()) curPageIdx -= curPageIdx % 2;
      query = {};
      pendingFlashId = null;
      pendingJumpChar = null;
      wantEndOfChapter = false;
      lastAnchor = pageFirstAnchor(pages[curPageIdx]);
      paraMarksCache = nb.marks || marksFor(ch, paras);
      root2.querySelector("#mHeadR").textContent = rightHeadTitle;
      markTocCurrent();
      mHudTabs.innerHTML = hudTabsHtml();
      if (panel) remountDeskPanel();
      if (typeof onChapterChange === "function") {
        onChapterChange({ ch, paras, figs, heading, chapLabel, mediaP });
      }
      renderCurrentView(false, true);
      watchMedia();
      if (!paginationComplete) runPagination(true);
    } catch (err) {
      triggerFallback(err);
    }
  }
  const mCurlStage = root2.querySelector("#mCurlStage");
  const mCurlUnder = root2.querySelector("#mCurlUnder");
  const mCurlUnderShadow = root2.querySelector("#mCurlUnderShadow");
  const mCurlFront = root2.querySelector("#mCurlFront");
  const mCurlFrontPage = root2.querySelector("#mCurlFrontPage");
  const mCurlFrontEdge = root2.querySelector("#mCurlFrontEdge");
  const mCurlBackPlane = root2.querySelector("#mCurlBackPlane");
  const mCurlBackContent = root2.querySelector("#mCurlBackContent");
  const mCurlBackShade = root2.querySelector("#mCurlBackShade");
  const mCurl = {
    active: false,
    animating: false,
    dir: null,
    pointerId: null,
    startX: 0,
    startY: 0,
    lastX: 0,
    lastT: 0,
    vx: 0,
    fx: 393,
    fy: 852,
    startedDrag: false,
    rafId: 0,
    w: 393,
    h: 852,
    cross: null
    // 跨章卷页时 = 相邻章 nb；章内为 null
  };
  function buildMobileCloneCanvas(pgIdx, src = curSrc()) {
    const pgs = src.pages;
    const pg = pgs[pgIdx];
    const ghostPg = pgIdx + 1 < pgs.length ? pgs[pgIdx + 1] : pgIdx > 0 ? pgs[pgIdx - 1] : null;
    const wrap = document.createElement("div");
    wrap.className = "paper-book";
    wrap.innerHTML = `<div class="folio-head"><span>${esc(book2.title)}</span><span>${esc(src.headR)}</span></div><div class="folio-line"></div><div class="page-viewport"><section class="book-page-sheet">${buildPageInnerHtml(pg, ghostPg, src)}</section></div><div class="folio-foot"><span>${pgIdx + 1} / ${totalLabel(src)}</span></div>`;
    return wrap;
  }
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
    mCurl.active = false;
    mCurl.animating = false;
    mCurl.startedDrag = false;
    mCurl.cross = null;
    mCurlStage.hidden = true;
    mCurlUnder.innerHTML = "";
    mCurlFrontPage.innerHTML = "";
    mCurlBackContent.innerHTML = "";
  }
  const mCurlEls = { front: mCurlFront, backPlane: mCurlBackPlane, underShadow: mCurlUnderShadow, frontEdge: mCurlFrontEdge, backShade: mCurlBackShade };
  function renderMobileCurlAt(fx, fy, startY) {
    return drawMobileCurl(mCurlEls, mCurl.w, mCurl.h, fx, fy, startY, isNight());
  }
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
          playFlipSound2();
        } else if (commit !== null && commit !== void 0) {
          curPageIdx = commit;
          renderCurrentView(false, true);
          playFlipSound2();
        }
      }
    }
    mCurl.rafId = requestAnimationFrame(tick);
  }
  function autoCurlMobileCross(dir, nb) {
    if (mCurl.animating || mCurl.active) return;
    if (mobileEl.classList.contains("hud-open")) setHud(false);
    if (dir === "next") {
      mountMobileCurl(curPageIdx, 0, curSrc(), nbSrc(nb));
      const W = mCurl.w, H = mCurl.h;
      mCurl.dir = "next";
      mCurl.cross = nb;
      mCurl.active = true;
      mCurl.fx = W - 24;
      mCurl.fy = H - 40;
      mCurl.startY = H - 40;
      renderMobileCurlAt(mCurl.fx, mCurl.fy, mCurl.startY);
      animateMobileCurlTo(-6, H - 18, () => switchChapter(nb, 0));
    } else {
      const land = landingIndex("prev", false, nb.pages.length);
      mountMobileCurl(land, curPageIdx, nbSrc(nb), curSrc());
      const W = mCurl.w, H = mCurl.h;
      mCurl.dir = "prev";
      mCurl.cross = nb;
      mCurl.active = true;
      mCurl.fx = 24;
      mCurl.fy = H - 40;
      mCurl.startY = H - 40;
      renderMobileCurlAt(mCurl.fx, mCurl.fy, mCurl.startY);
      animateMobileCurlTo(W, H, () => switchChapter(nb, land));
    }
  }
  function mobileNext() {
    if (mCurl.animating || mCurl.active) return;
    if (curPageIdx < pages.length - 1) {
      curPageIdx++;
      renderCurrentView(true);
      playFlipSound2();
      return;
    }
    if (!paginationComplete) return;
    const nb = readyNeighbor("next");
    if (nb) autoCurlMobileCross("next", nb);
    else stepNextChapter();
  }
  function mobilePrev() {
    if (mCurl.animating || mCurl.active) return;
    if (curPageIdx > 0) {
      curPageIdx--;
      renderCurrentView(true);
      playFlipSound2();
      return;
    }
    const nb = ch > 0 ? readyNeighbor("prev") : null;
    if (nb) autoCurlMobileCross("prev", nb);
    else stepPrevChapter();
  }
  function setHud(open) {
    mobileEl.classList.toggle("hud-open", open);
  }
  paperBookEl.addEventListener("pointerdown", (e) => {
    if (isDesktop() || mCurl.animating || e.button !== void 0 && e.button !== 0) return;
    if (e.target.closest("[data-zoom-src]") || e.target.closest("[data-id]")) return;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    const pr = mobileEl.getBoundingClientRect();
    mCurl.pointerId = e.pointerId;
    mCurl.w = pr.width || 393;
    mCurl.h = pr.height || 852;
    mCurl.startX = mCurl.lastX = mCurl.fx = e.clientX - pr.left;
    mCurl.startY = mCurl.fy = e.clientY - pr.top;
    mCurl.lastT = performance.now();
    mCurl.vx = 0;
    mCurl.startedDrag = false;
    mCurl.dir = null;
    try {
      paperBookEl.setPointerCapture(e.pointerId);
    } catch (err) {
    }
  });
  paperBookEl.addEventListener("pointermove", (e) => {
    if (mCurl.pointerId !== e.pointerId || mCurl.animating) return;
    const pr = mobileEl.getBoundingClientRect();
    const x = e.clientX - pr.left, y = e.clientY - pr.top;
    const dx = x - mCurl.startX, dy = y - mCurl.startY;
    const now = performance.now(), dt = Math.max(1, now - mCurl.lastT);
    mCurl.vx = 0.6 * mCurl.vx + 0.4 * ((x - mCurl.lastX) / dt);
    mCurl.lastX = x;
    mCurl.lastT = now;
    const inCorner = mCurl.startY > mCurl.h * 0.55 && (mCurl.startX > mCurl.w * 0.55 || mCurl.startX < mCurl.w * 0.45);
    if (!mCurl.startedDrag) {
      if (Math.hypot(dx, dy) < (inCorner ? 5 : 10)) return;
      if (!inCorner && Math.abs(dy) > Math.abs(dx) * 1.1) return;
      if (mobileEl.classList.contains("hud-open")) setHud(false);
      if (dx < -3 && curPageIdx < pages.length - 1) {
        mCurl.dir = "next";
        mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(curPageIdx, curPageIdx + 1);
      } else if (dx > 3 && curPageIdx > 0) {
        mCurl.dir = "prev";
        mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(curPageIdx - 1, curPageIdx);
      } else if (dx < -3 && curPageIdx >= pages.length - 1 && paginationComplete && readyNeighbor("next")) {
        const nb = readyNeighbor("next");
        mCurl.dir = "next";
        mCurl.cross = nb;
        mCurl.startedDrag = mCurl.active = true;
        mountMobileCurl(curPageIdx, 0, curSrc(), nbSrc(nb));
      } else if (dx > 3 && curPageIdx === 0 && ch > 0 && readyNeighbor("prev")) {
        const nb = readyNeighbor("prev");
        mCurl.dir = "prev";
        mCurl.cross = nb;
        mCurl.startedDrag = mCurl.active = true;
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
    mCurl.fx = x;
    mCurl.fy = y;
    renderMobileCurlAt(x, y, mCurl.startY);
  });
  paperBookEl.addEventListener("pointerup", (e) => {
    if (mCurl.pointerId !== e.pointerId) return;
    mCurl.pointerId = null;
    try {
      paperBookEl.releasePointerCapture(e.pointerId);
    } catch (err) {
    }
    if (mCurl.startedDrag && mCurl.active) {
      const t = Math.max(0, Math.min(1, (mCurl.w - mCurl.fx) / mCurl.w));
      const nb = mCurl.cross;
      if (mCurl.dir === "next") {
        t > 0.45 || mCurl.vx < -0.45 && t > 0.14 ? animateMobileCurlTo(-6, mCurl.h - 18, nb ? () => switchChapter(nb, 0) : curPageIdx + 1) : animateMobileCurlTo(mCurl.w, mCurl.h, null);
      } else {
        const land = nb ? landingIndex("prev", false, nb.pages.length) : 0;
        t < 0.55 || mCurl.vx > 0.45 && t < 0.86 ? animateMobileCurlTo(mCurl.w, mCurl.h, nb ? () => switchChapter(nb, land) : curPageIdx - 1) : animateMobileCurlTo(-6, mCurl.h - 18, null);
      }
      return;
    }
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    if (mobileEl.classList.contains("hud-open")) {
      setHud(false);
      return;
    }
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
    if (z) {
      openLightbox(z.dataset.zoomSrc);
      return;
    }
    const m = e.target.closest("mark[data-id], .ink-mark[data-id]");
    if (m) {
      const a = (store.annos[slug]?.[ch]?.annos || []).find((x) => x.id === m.dataset.id);
      onOpenPanelSheet(a ? annoKind(a) : "thought");
    }
  });
  mBtnPrev.addEventListener("click", mobilePrev);
  mBtnNext.addEventListener("click", mobileNext);
  root2.querySelector("#mBtnGear").addEventListener("click", onOpenSettings);
  mHudTabs.addEventListener("click", (e) => {
    const b = e.target.closest("[data-hud-act]");
    if (!b) return;
    const act = b.dataset.hudAct;
    setHud(false);
    if (act === "shelf") {
      location.hash = "#/";
      return;
    }
    if (act === "toc") onOpenToc();
    else onOpenPanelSheet(act);
  });
  const dCurlStage = root2.querySelector("#dCurlStage");
  const dUnderLeft = root2.querySelector("#dUnderLeft");
  const dUnderRight = root2.querySelector("#dUnderRight");
  const dUnderShadow = root2.querySelector("#dUnderShadow");
  const dFront = root2.querySelector("#dFront");
  const dFrontInner = root2.querySelector("#dFrontInner");
  const dFrontEdge = root2.querySelector("#dFrontEdge");
  const dBackWrap = root2.querySelector("#dBackWrap");
  const dBackPlane = root2.querySelector("#dBackPlane");
  const dBackInner = root2.querySelector("#dBackInner");
  const dBackShade = root2.querySelector("#dBackShade");
  const spCurl = {
    active: false,
    animating: false,
    dir: null,
    fromLeft: 0,
    toLeft: 2,
    pointerId: null,
    startX: 0,
    startY: 0,
    lastX: 0,
    lastT: 0,
    vx: 0,
    fx: 786,
    fy: 780,
    startedDrag: false,
    rafId: 0,
    cross: null,
    crossLand: 0
    // 跨章卷页：相邻章 nb 与落脚左页
  };
  function mountSpreadCurl(dir, fromLeft, toLeft, toSrc = curSrc()) {
    spCurl.dir = dir;
    spCurl.fromLeft = fromLeft;
    spCurl.toLeft = toLeft;
    const fromSrc = curSrc();
    dUnderLeft.innerHTML = "";
    dUnderRight.innerHTML = "";
    dFrontInner.innerHTML = "";
    dBackInner.innerHTML = "";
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
    spCurl.active = false;
    spCurl.animating = false;
    spCurl.startedDrag = false;
    spCurl.cross = null;
    dCurlStage.hidden = true;
    dUnderLeft.innerHTML = "";
    dUnderRight.innerHTML = "";
    dFrontInner.innerHTML = "";
    dBackInner.innerHTML = "";
  }
  const dCurlEls = { front: dFront, backPlane: dBackPlane, underShadow: dUnderShadow, frontEdge: dFrontEdge, backShade: dBackShade };
  function renderSpreadCurlAt(fx, fy, startY) {
    return drawSpreadCurl(dCurlEls, spCurl.dir, deskDims.halfW, deskDims.bookH, fx, fy, startY, isNight());
  }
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
          playFlipSound2();
        } else if (commit !== null && commit !== void 0) {
          curPageIdx = commit;
          renderCurrentView(false, true);
          playFlipSound2();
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
      spCurl.active = true;
      spCurl.fx = W - 24;
      spCurl.fy = H - 50;
      spCurl.startY = H - 50;
      animateSpreadCurlTo(0, H - 12, curPageIdx + 2);
    } else if (paginationComplete) {
      const nb = readyNeighbor("next");
      if (!nb) {
        stepNextChapter();
        return;
      }
      mountSpreadCurl("next", curPageIdx, 0, nbSrc(nb));
      spCurl.cross = nb;
      spCurl.crossLand = 0;
      spCurl.active = true;
      spCurl.fx = W - 24;
      spCurl.fy = H - 50;
      spCurl.startY = H - 50;
      animateSpreadCurlTo(0, H - 12, () => switchChapter(nb, 0));
    }
  }
  function flipSpreadPrev() {
    if (spCurl.animating || spCurl.active) return;
    const W = deskDims.halfW * 2, H = deskDims.bookH;
    if (curPageIdx - 2 >= 0) {
      mountSpreadCurl("prev", curPageIdx, curPageIdx - 2);
      spCurl.active = true;
      spCurl.fx = 24;
      spCurl.fy = H - 50;
      spCurl.startY = H - 50;
      animateSpreadCurlTo(W, H - 12, curPageIdx - 2);
    } else {
      const nb = ch > 0 ? readyNeighbor("prev") : null;
      if (!nb) {
        stepPrevChapter();
        return;
      }
      const land = landingIndex("prev", true, nb.pages.length);
      mountSpreadCurl("prev", curPageIdx, land, nbSrc(nb));
      spCurl.cross = nb;
      spCurl.crossLand = land;
      spCurl.active = true;
      spCurl.fx = 24;
      spCurl.fy = H - 50;
      spCurl.startY = H - 50;
      animateSpreadCurlTo(W, H - 12, () => switchChapter(nb, land));
    }
  }
  dSpreadBook.addEventListener("pointerdown", (e) => {
    if (!isDesktop() || spCurl.animating || e.button !== void 0 && e.button !== 0) return;
    if (e.target.closest("[data-zoom-src]") || e.target.closest("[data-id]") || e.target.closest("[data-next-ch]")) return;
    const br = dSpreadBook.getBoundingClientRect();
    const x = e.clientX - br.left, y = e.clientY - br.top;
    const W = br.width, H = br.height;
    const inFlipZone = x > W * 0.78 || x < W * 0.22 || y > H * 0.72 && (x > W * 0.62 || x < W * 0.38);
    if (!inFlipZone) return;
    spCurl.pointerId = e.pointerId;
    spCurl.startX = spCurl.lastX = spCurl.fx = x;
    spCurl.startY = spCurl.fy = y;
    spCurl.lastT = performance.now();
    spCurl.vx = 0;
    spCurl.startedDrag = false;
    spCurl.dir = null;
    try {
      dSpreadBook.setPointerCapture(e.pointerId);
    } catch (err) {
    }
  });
  dSpreadBook.addEventListener("pointermove", (e) => {
    if (spCurl.pointerId !== e.pointerId || spCurl.animating) return;
    const br = dSpreadBook.getBoundingClientRect();
    const x = e.clientX - br.left, y = e.clientY - br.top;
    const dx = x - spCurl.startX, dy = y - spCurl.startY;
    const now = performance.now(), dt = Math.max(1, now - spCurl.lastT);
    spCurl.vx = 0.6 * spCurl.vx + 0.4 * ((x - spCurl.lastX) / dt);
    spCurl.lastX = x;
    spCurl.lastT = now;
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
        spCurl.cross = nb;
        spCurl.crossLand = 0;
        mountSpreadCurl("next", curPageIdx, 0, nbSrc(nb));
      } else if (dx > 2 && spCurl.startX < deskDims.halfW && curPageIdx === 0 && ch > 0 && readyNeighbor("prev")) {
        const nb = readyNeighbor("prev");
        const land = landingIndex("prev", true, nb.pages.length);
        spCurl.startedDrag = spCurl.active = true;
        spCurl.cross = nb;
        spCurl.crossLand = land;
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
    spCurl.fx = x;
    spCurl.fy = y;
    renderSpreadCurlAt(x, y, spCurl.startY);
  });
  dSpreadBook.addEventListener("pointerup", (e) => {
    if (spCurl.pointerId !== e.pointerId) return;
    spCurl.pointerId = null;
    try {
      dSpreadBook.releasePointerCapture(e.pointerId);
    } catch (err) {
    }
    const W = deskDims.halfW * 2, H = deskDims.bookH;
    if (spCurl.startedDrag && spCurl.active) {
      const nb = spCurl.cross, land = spCurl.crossLand;
      if (spCurl.dir === "next") {
        const u = (W - spCurl.fx) / W;
        u > 0.45 || spCurl.vx < -0.5 && u > 0.14 ? animateSpreadCurlTo(0, H - 12, nb ? () => switchChapter(nb, land) : curPageIdx + 2) : animateSpreadCurlTo(W, H, null);
      } else {
        const u = spCurl.fx / W;
        u > 0.45 || spCurl.vx > 0.5 && u > 0.14 ? animateSpreadCurlTo(W, H - 12, nb ? () => switchChapter(nb, land) : curPageIdx - 2) : animateSpreadCurlTo(0, H, null);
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
    if (e.target.closest("[data-next-ch]")) {
      flipSpreadNext();
      return;
    }
    const z = e.target.closest("[data-zoom-src]");
    if (z) {
      openLightbox(z.dataset.zoomSrc);
      return;
    }
    const m = e.target.closest("mark[data-id], .ink-mark[data-id]");
    if (m && panel) {
      const id = m.dataset.id;
      const a = (store.annos[slug]?.[ch]?.annos || []).find((x) => x.id === id);
      if (a) panel.setTab(annoKind(a));
      requestAnimationFrame(() => {
        const it = dPanelHost.querySelector(`.item[data-id="${CSS.escape(id)}"]`);
        if (it) {
          it.scrollIntoView({ block: "center", behavior: "smooth" });
          it.classList.add("focus");
          setTimeout(() => it.classList.remove("focus"), 1600);
        }
      });
    }
  });
  dBtnPrev.addEventListener("click", flipSpreadPrev);
  dBtnNext.addEventListener("click", flipSpreadNext);
  dToc.addEventListener("click", (e) => {
    const li = e.target.closest("li[data-ch]");
    if (li) goChapter2(Number(li.dataset.ch));
  });
  root2.querySelector("#dBtnFocus").addEventListener("click", () => desktopEl.classList.add("focus-mode"));
  root2.querySelector("#dBtnRestore").addEventListener("click", () => desktopEl.classList.remove("focus-mode"));
  root2.querySelector("#dBtnGear").addEventListener("click", onOpenSettings);
  dBtnTheme.addEventListener("click", () => setSetting("paperTheme", isNight() ? "day" : "night"));
  dBtnSound.addEventListener("click", () => setSetting("flipSound", getSettings().flipSound === "off" ? "on" : "off"));
  function mountDeskPanel(tab = null) {
    if (panel) return;
    const initialTab = tab || (query.panel === "highlight" || query.panel === "thought" ? query.panel : "thought");
    panel = mountPanel(dPanelHost, {
      slug,
      curCh: ch,
      tab: initialTab,
      onJump: (targetCh, id) => jumpToAnno(targetCh, id),
      onSeen: () => {
        if (!disposed) mHudTabs.innerHTML = hudTabsHtml();
      },
      onMutated: () => {
        if (!disposed) refreshAnnotations();
      }
    });
    const observer = new MutationObserver(() => {
      const pEl = dPanelHost.querySelector(".panel");
      if (pEl && !pEl.dataset.scrollBound) {
        pEl.dataset.scrollBound = "1";
        attachScrollReveal(pEl);
      }
    });
    observer.observe(dPanelHost, { childList: true });
    const firstPanel = dPanelHost.querySelector(".panel");
    if (firstPanel) {
      firstPanel.dataset.scrollBound = "1";
      attachScrollReveal(firstPanel);
    }
    panel._obs = observer;
  }
  if (isDesktop()) mountDeskPanel();
  function remountDeskPanel() {
    const onTab = dPanelHost.querySelector(".ptabs button.on");
    const tab = onTab && (onTab.dataset.tab === "highlight" || onTab.dataset.tab === "thought") ? onTab.dataset.tab : "thought";
    if (panel && panel._obs) panel._obs.disconnect();
    panel = null;
    const fresh = dPanelHost.cloneNode(false);
    dPanelHost.replaceWith(fresh);
    dPanelHost = fresh;
    mountDeskPanel(tab);
  }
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
    for (; ; ) {
      const j = pText.indexOf(text, pos);
      if (j < 0 || j >= off) break;
      cnt++;
      pos = j + text.length;
    }
    return { text, p, o: cnt, rect: range.getBoundingClientRect() };
  }
  let selTimer = 0;
  function onSelChange() {
    clearTimeout(selTimer);
    selTimer = setTimeout(() => {
      if (disposed) return;
      const info = getPaperSelectionInfo();
      if (!info) {
        popEl.hidden = true;
        return;
      }
      pendingSel = info;
      popEl.hidden = false;
      popEl.style.setProperty("--pop-top", `${Math.max(20, info.rect.top - 44)}px`);
      popEl.style.setProperty("--pop-left", `${Math.max(16, Math.min(window.innerWidth - 150, info.rect.left))}px`);
    }, 180);
  }
  document.addEventListener("selectionchange", onSelChange);
  popEl.addEventListener("click", (e) => {
    const b = e.target.closest("[data-kind]");
    if (!b || !pendingSel) return;
    const pend = pendingSel;
    const annoCh = ch;
    popEl.hidden = true;
    window.getSelection()?.removeAllRanges();
    openCompose({
      slug,
      ch: annoCh,
      anchor: pend.text,
      p: pend.p,
      o: pend.o,
      kind: b.dataset.kind,
      book: { authorActor: authorActor(book2) },
      onSaved: async () => {
        await reloadChapterAnnos(slug, annoCh);
        if (disposed || annoCh !== ch) return;
        refreshAnnotations();
      }
    });
  });
  function refreshAnnotations() {
    buildMarksMap();
    mHudTabs.innerHTML = hudTabsHtml();
    if (panel) panel.render();
    renderCurrentView(false);
  }
  function attachAudioToCurrentHost() {
    if (!mediaData || !mediaData.audio || !mediaData.audio.length) return;
    const host = isDesktop() ? dAudioSlot : mAudioSlot;
    const other = isDesktop() ? mAudioSlot : dAudioSlot;
    other.hidden = true;
    host.hidden = false;
    if (!audioMount) {
      audioMount = mountChapterMedia(host, {
        slug,
        ch,
        media: { banner: null, audio: mediaData.audio, images: [] }
      });
    } else if (other.firstChild && host !== other) {
      while (other.firstChild) host.appendChild(other.firstChild);
    }
  }
  function measureViewportGrid() {
    const fsKey = getSettings().fontSize || "m";
    if (isDesktop()) {
      const vw = window.innerWidth, vh = window.innerHeight;
      const sideSpace = vw <= 1360 ? 196 + 248 + 14 * 4 : 236 + 296 + 24 * 4;
      const maxSpreadW = Math.max(560, Math.min(786, vw - sideSpace));
      const halfW = Math.floor(maxSpreadW / 2);
      const bookH = Math.max(560, Math.min(780, vh - 76));
      deskDims = { halfW, bookH };
      paperRoot.style.setProperty("--desk-half-w", `${halfW}px`);
      paperRoot.style.setProperty("--desk-spread-w", `${halfW * 2}px`);
      paperRoot.style.setProperty("--desk-book-h", `${bookH}px`);
      const bodyW2 = halfW - 64;
      const bodyH = bookH - (41 + 1 + 20 + 66);
      const g2 = computeGrid(fsKey, bodyW2, bodyH);
      paperRoot.style.setProperty("--paper-fs", `${g2.fontSize}px`);
      paperRoot.style.setProperty("--paper-lh", `${g2.lineHeight}px`);
      paperRoot.style.setProperty("--paper-grid-h", `${g2.gridHeight}px`);
      return g2;
    }
    const vr = mViewport.getBoundingClientRect();
    const bodyW = Math.max(200, (vr.width || window.innerWidth) - 56);
    const rawH = Math.max(300, (vr.height || window.innerHeight - 120) - 20);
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
    const memChar = recallSessionChar(slug, ch);
    if (memChar !== null && (!saved || saved.ch === ch)) return memChar;
    if (saved && saved.ch === ch && saved.page > 0) {
      return legacyPageToTargetChar(saved.page, paras);
    }
    return 0;
  }
  async function runPagination(preserveAnchor = false) {
    if (disposed || failed) return;
    const gen = ++paginateGen;
    if (preserveAnchor && pages.length) {
      lastAnchor = pageFirstAnchor(pages[curPageIdx]);
      wantEndOfChapter = false;
    }
    if (activePaginator) {
      activePaginator.cancel();
      activePaginator = null;
    }
    if (measurer) {
      measurer.dispose();
      measurer = null;
    }
    nbStore.drop();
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
        grid
      });
      const cacheKey = makeCacheKey({
        slug,
        ch,
        grid,
        paras,
        banner: bannerSrc,
        figs,
        computedFontFamily: measurer.computedFontFamily,
        computedLineHeight: measurer.computedLineHeight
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
          if (!snap.length) {
            triggerFallback(new Error("empty pagination result"));
            return;
          }
          pages = snap;
          paginationComplete = isDone;
          if (wantEndOfChapter && isDone) {
            curPageIdx = isDesktop() ? Math.max(0, pages.length - 1 - (pages.length - 1) % 2) : pages.length - 1;
            wantEndOfChapter = false;
          } else {
            curPageIdx = isDesktop() ? targetIdx - targetIdx % 2 : targetIdx;
          }
          renderCurrentView(false, true);
        },
        onProgress(snap) {
          if (disposed || failed || gen !== paginateGen) return;
          pages = snap;
          if (pendingJumpChar !== null && pages.length && pages[pages.length - 1].charEnd > pendingJumpChar) {
            const idx = findPageByChar(pages, pendingJumpChar);
            pendingJumpChar = null;
            curPageIdx = isDesktop() ? idx - idx % 2 : idx;
            renderCurrentView(true, true);
            return;
          }
          updateStatAndProgress(false);
        },
        onDone(full) {
          if (disposed || failed || gen !== paginateGen) return;
          if (measurer) {
            measurer.dispose();
            measurer = null;
          }
          if (!full.length) {
            triggerFallback(new Error("empty pagination result"));
            return;
          }
          pages = full;
          paginationComplete = true;
          if (pendingJumpChar !== null) {
            const idx = findPageByChar(pages, pendingJumpChar);
            pendingJumpChar = null;
            curPageIdx = isDesktop() ? idx - idx % 2 : idx;
            renderCurrentView(true, true);
          } else if (wantEndOfChapter) {
            curPageIdx = isDesktop() ? Math.max(0, pages.length - 1 - (pages.length - 1) % 2) : pages.length - 1;
            wantEndOfChapter = false;
            renderCurrentView(false, true);
          } else {
            updateStatAndProgress(true);
          }
          maybePrefetch();
        }
      });
    } catch (err) {
      if (gen === paginateGen) triggerFallback(err);
    }
  }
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
      lastBoxW = w;
      lastBoxH = h;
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
    if (activePaginator) {
      activePaginator.cancel();
      activePaginator = null;
    }
    if (measurer) {
      measurer.dispose();
      measurer = null;
    }
    if (resizeObs) {
      resizeObs.disconnect();
      resizeObs = null;
    }
    if (audioMount) {
      audioMount.dispose();
      audioMount = null;
    }
    nbStore.drop();
    if (panel && panel._obs) {
      panel._obs.disconnect();
      panel._obs = null;
    }
    panel = null;
    document.removeEventListener("selectionchange", onSelChange);
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("resize", scheduleRelayout);
    window.removeEventListener("nook:settings", onSettingsChange);
    document.body.classList.remove("in-paper-reader");
  }
  lastBoxW = Math.round(paperRoot.clientWidth || window.innerWidth);
  lastBoxH = Math.round(paperRoot.clientHeight || window.innerHeight);
  runPagination(false);
  return {
    refreshAnnotations,
    jumpToAnno,
    getAnchor() {
      return pages.length ? pageFirstAnchor(pages[curPageIdx]) : lastAnchor;
    },
    dispose: cleanupAll
  };
}

// app/web/js/reader.js?v=v2
var PAGE_CHARS2 = 1100;
var FIG_WAIT_MS = 1500;
var ctx2 = null;
function within(p, ms) {
  let timer = 0;
  return Promise.race([p, new Promise((resolve) => {
    timer = setTimeout(() => resolve(null), ms);
  })]).finally(() => clearTimeout(timer));
}
function tint2(hex, alpha) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex));
  if (!m) return hex;
  return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${alpha})`;
}
function dotBg(actors) {
  const cols = actors.map((k) => (PEOPLE[k] || PEOPLE.user).color);
  if (cols.length <= 1) return cols[0] || PEOPLE.user.color;
  const step = 100 / cols.length;
  return `conic-gradient(${cols.map((c, i) => `${c} ${i * step}% ${(i + 1) * step}%`).join(",")})`;
}
function paginateCount(paras) {
  let pages = 0, n = 0;
  for (const p of paras) {
    n += p.length;
    if (n >= PAGE_CHARS2) {
      pages++;
      n = 0;
    }
  }
  return Math.max(1, pages + (n ? 1 : 0));
}
function deco(para, annos, pi) {
  const marks = resolveParaMarks(para, annos, pi);
  if (!marks.length) return esc(para);
  let out = "", pos = 0;
  for (const m of marks) {
    if (m.start > pos) out += esc(para.slice(pos, m.start));
    out += `<mark class="hl" data-id="${esc(m.id)}" style="--hl:${tint2(m.color, 0.32)};--hl-flash:${tint2(m.color, 0.5)}">${esc(para.slice(m.start, m.end))}</mark>`;
    if (m.writers.length) out += `<i class="hl-dot" data-id="${esc(m.id)}" style="background:${dotBg(m.writers)}"></i>`;
    pos = m.end;
  }
  return out + esc(para.slice(pos));
}
function textHtml() {
  const annos = placeAnnos(store.annos[ctx2.slug]?.[ctx2.ch]?.annos || [], ctx2.paras);
  const figs = ctx2.figs;
  if (!ctx2.paras.length) return `${figuresHtml(figs[0])}<p class="empty">（本章为空）</p>`;
  return figuresHtml(figs[0]) + ctx2.paras.map((p, i) => `<p data-pi="${i}">${deco(p, annos, i)}</p>${figuresHtml(figs[i + 1])}`).join("");
}
function tocHtml(book2, cur) {
  return `<ul class="toc">${book2.chapters.map((t, i) => `<li class="${i === cur ? "cur" : ""}" data-ch="${i}"><span><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(stripChapterNo(t))}${chapterDateLabel(book2, i) ? `<span class="d">${esc(chapterDateLabel(book2, i))}</span>` : ""}</span></li>`).join("")}</ul>`;
}
function tabbarHtml() {
  const n = (k) => (store.annos[ctx2.slug]?.[ctx2.ch]?.annos || []).filter((a) => annoKind(a) === k).length;
  const has = (k) => bookUnread(ctx2.slug, k).length > 0;
  return `<button type="button" data-open="shelf">书架</button>
    <button type="button" data-open="toc">目录</button>
    <button type="button" data-open="highlight" class="${has("highlight") ? "has" : ""}">划线 ${n("highlight")}</button>
    <button type="button" data-open="thought" class="${has("thought") ? "has" : ""}">想法 ${n("thought")}</button>`;
}
function refreshAfterChange() {
  if (!ctx2) return;
  if (ctx2.paper) {
    ctx2.paper.refreshAnnotations();
    return;
  }
  const read = ctx2.root.querySelector(".read");
  if (read) read.innerHTML = textHtml();
  const tb = ctx2.root.querySelector(".tabbar");
  if (tb) tb.innerHTML = tabbarHtml();
  if (ctx2.panel) ctx2.panel.render();
  const stat = ctx2.root.querySelector(".stat");
  if (stat) stat.innerHTML = statHtml();
}
function statHtml() {
  const annos = store.annos[ctx2.slug]?.[ctx2.ch]?.annos || [];
  const h = annos.filter((a) => annoKind(a) === "highlight").length;
  return `划线 ${h}　·　想法 ${annos.length - h}<br>${ctx2.book.updated ? `更新 ${esc(ctx2.book.updated)}<br>` : ""}<span id="pct">读到 ${Math.round(ctx2.maxRatio * 100)}%</span>`;
}
function goChapter(ch, id, opts = {}) {
  const qs = [];
  if (id) qs.push(`a=${encodeURIComponent(id)}`);
  if (opts && opts.end) qs.push("end=1");
  location.hash = `#/read/${encodeURIComponent(ctx2.slug)}/${ch}${qs.length ? `?${qs.join("&")}` : ""}`;
}
function flashMark(id) {
  if (!ctx2) return false;
  if (ctx2.paper) return ctx2.paper.jumpToAnno(ctx2.ch, id);
  const m = ctx2.root.querySelector(`mark[data-id="${CSS.escape(id)}"]`);
  if (!m) return false;
  m.scrollIntoView({ block: "center", behavior: "smooth" });
  m.classList.add("flash");
  setTimeout(() => m.classList.remove("flash"), 1600);
  return true;
}
function onJump(ch, id) {
  if (ctx2 && ctx2.paper) {
    if (sheetOpen()) closeSheet();
    ctx2.paper.jumpToAnno(ch, id);
    return;
  }
  if (ch === ctx2.ch) {
    if (sheetOpen()) closeSheet();
    flashMark(id);
  } else goChapter(ch, id);
}
function openPanelSheet(tab) {
  const el = openSheet(
    `<button class="close" data-close aria-label="关闭">×</button><div id="psheet" style="margin-top:6px"></div>`,
    { onClose: () => {
      if (!ctx2) return;
      ctx2.panel = null;
      const tb = ctx2.root.querySelector(".tabbar");
      if (tb) tb.innerHTML = tabbarHtml();
      if (ctx2.paper) ctx2.paper.refreshAnnotations();
    } }
  );
  const onSeen = () => {
    if (!ctx2) return;
    const tb = ctx2.root.querySelector(".tabbar");
    if (tb) tb.innerHTML = tabbarHtml();
    if (ctx2.paper) ctx2.paper.refreshAnnotations();
  };
  ctx2.panel = mountPanel(el.querySelector("#psheet"), { slug: ctx2.slug, curCh: ctx2.ch, tab, onJump, onSeen });
}
function openTocSheet() {
  const el = openSheet(`<button class="close" data-close aria-label="关闭">×</button><div class="label">目录</div>${tocHtml(ctx2.book, ctx2.ch)}`);
  el.addEventListener("click", (e) => {
    const li = e.target.closest("li[data-ch]");
    if (li) {
      closeSheet();
      goChapter(Number(li.dataset.ch));
    }
  });
}
function selectionInfo() {
  const s = window.getSelection();
  if (!s || s.isCollapsed || !s.rangeCount) return null;
  const text = s.toString().trim();
  if (!text || text.length < 2 || text.length > 300) return null;
  const read = ctx2.root.querySelector(".read");
  if (!read.contains(s.anchorNode) || !read.contains(s.focusNode)) return null;
  const range = s.getRangeAt(0);
  const node = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
  const pEl = node && node.closest ? node.closest("p[data-pi]") : null;
  let p = null, o = null;
  if (pEl) {
    p = Number(pEl.dataset.pi);
    const r = document.createRange();
    r.selectNodeContents(pEl);
    r.setEnd(range.startContainer, range.startOffset);
    const off = r.toString().length;
    const pText = ctx2.paras[p] || "";
    let cnt = 0, pos = 0;
    for (; ; ) {
      const j = pText.indexOf(text, pos);
      if (j < 0 || j >= off) break;
      cnt++;
      pos = j + text.length;
    }
    o = cnt;
  }
  return { text, p, o, rect: range.getBoundingClientRect() };
}
function showPop() {
  const info = selectionInfo();
  const pop = ctx2.root.querySelector(".pop");
  if (!info) {
    pop.hidden = true;
    return;
  }
  ctx2.pending = info;
  pop.hidden = false;
  pop.style.setProperty("--pop-top", `${Math.max(60, info.rect.top - 44)}px`);
  pop.style.setProperty("--pop-left", `${Math.max(16, info.rect.left)}px`);
}
function compose(kind) {
  const { slug, ch } = ctx2;
  const current2 = ctx2;
  const pend = ctx2.pending;
  ctx2.root.querySelector(".pop").hidden = true;
  if (!pend) return;
  window.getSelection().removeAllRanges();
  openCompose({
    slug: ctx2.slug,
    ch: ctx2.ch,
    anchor: pend.text,
    p: pend.p,
    o: pend.o,
    kind,
    book: { authorActor: authorActor(ctx2.book) },
    onSaved: async () => {
      await reloadChapterAnnos(slug, ch);
      if (ctx2 === current2) refreshAfterChange();
    }
  });
}
function isAhead(saved, ch, page) {
  if (!saved || !Number.isFinite(Number(saved.ch))) return true;
  const sc = Number(saved.ch), sp = Number(saved.page) || 0;
  return ch > sc || ch === sc && page > sp;
}
function persistProgress(page, ratio) {
  if (!ctx2) return;
  if (ratio > ctx2.maxRatio) ctx2.maxRatio = ratio;
  const shown = Math.round(ctx2.maxRatio * 100);
  const pct = ctx2.root.querySelector("#pct");
  if (pct) pct.textContent = `读到 ${shown}%`;
  const foot = ctx2.root.querySelector(".read-foot .pct");
  if (foot) foot.textContent = `${shown}%`;
  const cur = store.progress[ctx2.slug] || {};
  const gate = ctx2.progGate;
  if (gate ? gate.claim(ctx2.slug, ctx2.ch, page, cur) : cur.ch !== ctx2.ch || cur.page !== page) {
    const far = cur.furthest || (Number.isFinite(Number(cur.ch)) ? { ch: cur.ch, page: cur.page || 0 } : null);
    const seen = seenChapters(cur);
    const next = Object.assign({}, cur, {
      ch: ctx2.ch,
      page,
      resume: { ch: ctx2.ch, page },
      furthest: isAhead(far, ctx2.ch, page) ? { ch: ctx2.ch, page } : far,
      seen: seen.includes(ctx2.ch) ? seen : [...seen, ctx2.ch].sort((a, b) => a - b)
    });
    const slug = ctx2.slug;
    const ch = ctx2.ch;
    api.saveProgress(slug, ch, page).then((ok) => {
      if (ok) store.progress[slug] = next;
      else if (gate) gate.releaseOnFail(slug, ch, page);
    });
  }
  maybeFinish(ratio);
}
function saveProgress() {
  const el = ctx2.root.querySelector(".read-body");
  if (!el) return;
  const ratio = Math.min(1, Math.max(0, (window.scrollY + window.innerHeight - el.offsetTop) / Math.max(1, el.offsetHeight)));
  const page = Math.min(ctx2.pages - 1, Math.floor(ratio * ctx2.pages));
  persistProgress(page, ratio);
}
function currentDefaultAnchor() {
  if (!ctx2) return { pi: 0, offset: 0 };
  const ps = ctx2.root.querySelectorAll(".read p[data-pi]");
  for (const p of ps) {
    const r = p.getBoundingClientRect();
    if (r.bottom > 80) return { pi: Number(p.dataset.pi) || 0, offset: 0 };
  }
  return { pi: 0, offset: 0 };
}
function maybeFinish(ratio) {
  const b = ctx2.book;
  if (ratio < 0.97 || ctx2.ch !== b.chapters.length - 1 || bookStatus(b) === "finished") return;
  if (isOurs(b) && serialTag(b) !== "完结") return;
  const slug = ctx2.slug;
  api.setLibrary(slug, "finished").then((ok) => {
    if (ok) store.library[slug] = "finished";
  });
}
function disposeReader() {
  if (ctx2) ctx2.dispose();
  document.body.classList.remove("in-paper-reader");
  delete document.documentElement.dataset.paperBoot;
}
function chapterMeta(book2, ch) {
  const rawTitle = String(book2.chapters[ch] || "");
  const onlyNo = /^第\s*[0-9一二三四五六七八九十百]+\s*[章节部分回]\s*$/.test(rawTitle.trim());
  return { heading: rawTitle.trim() && !onlyNo ? stripChapterNo(rawTitle) : book2.title, chapLabelStr: chapterLabel(ch) };
}
function paperLoadingHtml(text, title = "") {
  const hint = `<div class="paper-loading-hint">${esc(text)}</div>`;
  return `<div class="paper-root paper-loading" data-paper-loading="1">
    <div class="paper-mobile-shell"><div class="paper-sheen"></div><div class="paper-book">
      <div class="folio-head"><span>${esc(title)}</span><span></span></div><div class="folio-line"></div>
      <div class="page-viewport"><section class="book-page-sheet">${hint}</section></div>
      <div class="folio-foot"><span></span></div>
    </div></div>
    <div class="paper-desktop-shell"><aside class="desk-left"></aside>
      <div class="spread-stage-wrap"><div class="spread-book"><div class="spread-static">
        <div class="spread-half"><div class="sp-page"><div class="sp-head"><span>${esc(title)}</span><span></span></div><div class="sp-line"></div><div class="sp-body"><div class="sp-grid-box">${hint}</div></div><div class="sp-foot"></div></div></div>
        <div class="spread-half"><div class="sp-page"><div class="sp-head"><span></span><span></span></div><div class="sp-line"></div><div class="sp-body"></div><div class="sp-foot"></div></div></div>
      </div><div class="spine-gutter"></div></div>
      <div class="spread-subhint" aria-hidden="true"><button type="button" tabindex="-1">‹ 上一页</button><span>·</span><button type="button" tabindex="-1">下一页 ›</button></div></div>
      <aside class="desk-right"></aside>
    </div>
  </div>`;
}
async function renderReader(root2, slug, ch, query, isCurrent = () => true) {
  const paperWanted = getSettings().pageStyle === "paper";
  delete document.documentElement.dataset.paperBoot;
  if (paperWanted) {
    document.body.classList.add("in-paper-reader");
    root2.innerHTML = paperLoadingHtml("翻到这一章…");
  } else {
    root2.innerHTML = `<div class="loading label">翻到这一章…</div>`;
  }
  const failPage = (html) => {
    document.body.classList.remove("in-paper-reader");
    root2.innerHTML = html;
  };
  let mediaP = loadChapterMedia(slug, ch);
  const book2 = await findBook(slug);
  if (!isCurrent()) return;
  if (!book2 || !(ch >= 0 && ch < book2.chapters.length)) {
    failPage(`<div class="err">没找到这一章。<a href="#/">← 回书架</a></div>`);
    return;
  }
  if (paperWanted) {
    const h = root2.querySelector(".paper-loading .folio-head span");
    if (h) h.textContent = book2.title;
  }
  let annosReady = false;
  const annosP = loadBookAnnotations(book2).then((loaded) => {
    annosReady = loaded;
    return loaded;
  });
  let chapter;
  try {
    chapter = await api.chapter(slug, ch);
  } catch (e) {
    if (isCurrent()) failPage(`<div class="err">这一章读不出来（${esc(e.message)}）。<a href="#/book/${encodeURIComponent(slug)}">← 回书页</a></div>`);
    return;
  }
  const paras = String(chapter.text || "").split("\n").map((s) => s.trim()).filter(Boolean);
  const media = await within(mediaP, FIG_WAIT_MS);
  if (!isCurrent()) return;
  if (!media) console.warn(`[正文插图] 素材清单 ${FIG_WAIT_MS}ms 内没到，本次正文先不放插图`);
  const figs = placeFigures(media ? media.images : [], paras.length, media ? media.base : "");
  ctx2 = { root: root2, slug, ch, book: book2, paras, figs, pages: paginateCount(paras), pending: null, panel: null, media: null, maxRatio: 0, progGate: createProgressGate() };
  const myCtx = ctx2;
  if (bookStatus(book2) === "unread") api.setLibrary(slug, "reading").then((ok) => {
    if (ok) store.library[slug] = "reading";
  });
  markOpened(slug);
  const legend = `<span class="legend">${legendHtml()}</span>`;
  let { heading, chapLabelStr } = chapterMeta(book2, ch);
  async function loadChapterData(c) {
    const mP = loadChapterMedia(slug, c);
    const got = await api.chapter(slug, c);
    const ps = String(got.text || "").split("\n").map((x) => x.trim()).filter(Boolean);
    const m = await within(mP, FIG_WAIT_MS);
    const fg = placeFigures(m ? m.images : [], ps.length, m ? m.base : "");
    const meta = chapterMeta(book2, c);
    return { paras: ps, figs: fg, media: m, mediaP: mP, heading: meta.heading, chapLabel: meta.chapLabelStr };
  }
  function onPaperChapterChange(info) {
    if (ctx2 !== myCtx) return;
    ch = info.ch;
    heading = info.heading;
    chapLabelStr = info.chapLabel;
    mediaP = info.mediaP;
    query = {};
    Object.assign(ctx2, {
      ch: info.ch,
      paras: info.paras,
      figs: info.figs,
      pages: paginateCount(info.paras),
      maxRatio: 0,
      pending: null
    });
    try {
      history.pushState(history.state, "", readHash(slug, info.ch));
    } catch (e) {
    }
    markOpened(slug);
  }
  let modeCleanup = () => {
  };
  function mountDefaultView(restoreAnchor, { skipInitialSave = false } = {}) {
    document.body.classList.remove("in-paper-reader");
    ctx2.paper = null;
    const prev = ch > 0 ? `<a href="#/read/${encodeURIComponent(slug)}/${ch - 1}">← 上一章</a>` : `<a class="none">·</a>`;
    const next = ch + 1 < book2.chapters.length ? `<a href="#/read/${encodeURIComponent(slug)}/${ch + 1}">下一章 →</a>` : `<a href="#/book/${encodeURIComponent(slug)}">回到书页 →</a>`;
    root2.innerHTML = `
      <div class="read-page">
        <div class="read-topbar" id="read-topbar"><a href="#/">← 书架</a><span class="tb-sep">·</span><span class="tb-title">${esc(book2.title)}</span><span class="tb-sep">·</span><span>第 ${ch + 1} 章</span></div>
        <aside class="read-side">
          <div class="label">${book2.author ? esc(book2.author) + " 著" : "导入的书"}</div>
          <div class="book-title serif"><a href="#/book/${encodeURIComponent(slug)}">${esc(book2.title)}</a></div>
          ${tocHtml(book2, ch)}
          <div class="label" style="margin-top:36px">这一章</div>
          <div class="stat">${statHtml()}</div>
        </aside>
        <section>
          <div class="read-top"><a class="label" href="#/book/${encodeURIComponent(slug)}">← ${esc(book2.title)}</a><button type="button" class="gear" aria-label="阅读设置" title="阅读设置">⚙</button></div>
          <div class="read-body">
            <div class="chap-label">${esc(chapLabelStr)}</div>
            <h2>${esc(heading)}</h2>
            <div class="chap-media" hidden></div>
            <div class="read">${textHtml()}</div>
            <div class="read-nav">${prev}${next}</div>
            <div class="read-foot">${legend}<span class="pct">0%</span></div>
          </div>
        </section>
        <aside class="read-col" id="readcol"></aside>
        <button type="button" class="gear gear-desk" aria-label="阅读设置" title="阅读设置">⚙</button>
        <div class="pop" hidden><button type="button" data-kind="highlight">划线</button><button type="button" data-kind="thought">写想法</button></div>
        <nav class="tabbar">${tabbarHtml()}</nav>
      </div>`;
    const col = root2.querySelector("#readcol");
    const desktop = () => window.matchMedia("(min-width: 900px)").matches;
    const initialTab = query.panel === "highlight" || query.panel === "thought" ? query.panel : null;
    if (desktop()) ctx2.panel = mountPanel(col, { slug, curCh: ch, tab: initialTab || "thought", onJump, onSeen: () => {
      if (ctx2 === myCtx && !ctx2.paper) root2.querySelector(".tabbar").innerHTML = tabbarHtml();
    } });
    else if (initialTab) openPanelSheet(initialTab);
    root2.querySelector(".read-side").addEventListener("click", (e) => {
      const li = e.target.closest("li[data-ch]");
      if (li) goChapter(Number(li.dataset.ch));
    });
    root2.querySelector(".tabbar").addEventListener("click", (e) => {
      const b = e.target.closest("[data-open]");
      if (!b) return;
      if (b.dataset.open === "shelf") {
        location.hash = "#/";
        return;
      }
      if (b.dataset.open === "toc") openTocSheet();
      else openPanelSheet(b.dataset.open);
    });
    root2.querySelectorAll(".gear").forEach((g) => g.addEventListener("click", openSettings));
    root2.querySelector(".pop").addEventListener("click", (e) => {
      const b = e.target.closest("[data-kind]");
      if (b) compose(b.dataset.kind);
    });
    root2.querySelector(".read").addEventListener("click", (e) => {
      const fig = e.target.closest(".read-fig img");
      if (fig) {
        openLightbox(fig.currentSrc || fig.src);
        return;
      }
      const m = e.target.closest("mark[data-id], .hl-dot[data-id]");
      if (!m) return;
      if (desktop()) {
        const it = col.querySelector(`.item[data-id="${CSS.escape(m.dataset.id)}"]`);
        if (it) {
          it.scrollIntoView({ block: "center", behavior: "smooth" });
          it.classList.add("focus");
          setTimeout(() => it.classList.remove("focus"), 1600);
        }
      } else {
        const a = store.annos[slug]?.[ch]?.annos.find((x) => x.id === m.dataset.id);
        openPanelSheet(a ? annoKind(a) : "thought");
      }
    });
    let selTimer = 0, scrollTimer = 0, lastY = window.scrollY;
    const onSel = () => {
      clearTimeout(selTimer);
      selTimer = setTimeout(showPop, 180);
    };
    const onScroll = () => {
      clearTimeout(scrollTimer);
      scrollTimer = setTimeout(saveProgress, 400);
      const bar = root2.querySelector(".read-topbar");
      const y = window.scrollY;
      if (bar) {
        if (y < 30) bar.classList.remove("show");
        else if (y < lastY - 6) bar.classList.add("show");
        else if (y > lastY + 6) bar.classList.remove("show");
      }
      lastY = y;
    };
    document.addEventListener("selectionchange", onSel);
    window.addEventListener("scroll", onScroll, { passive: true });
    modeCleanup = () => {
      clearTimeout(selTimer);
      clearTimeout(scrollTimer);
      document.removeEventListener("selectionchange", onSel);
      window.removeEventListener("scroll", onScroll);
      if (myCtx.media) {
        myCtx.media.dispose();
        myCtx.media = null;
      }
      myCtx.panel = null;
    };
    mediaP.then((m) => {
      if (ctx2 !== myCtx || ctx2.paper || !m.banner && !m.audio.length) return;
      const slot = root2.querySelector(".chap-media");
      if (!slot) return;
      slot.hidden = false;
      myCtx.media = mountChapterMedia(slot, { slug, ch, media: m });
    });
    const p = store.progress[slug];
    requestAnimationFrame(() => {
      if (ctx2 !== myCtx || ctx2.paper) return;
      if (restoreAnchor && Number.isInteger(restoreAnchor.pi)) {
        const targetP = root2.querySelector(`.read p[data-pi="${restoreAnchor.pi}"]`);
        if (targetP) {
          targetP.scrollIntoView({ block: "start" });
          if (!skipInitialSave) saveProgress();
          return;
        }
      }
      if (query.a && flashMark(query.a)) {
        if (!skipInitialSave) saveProgress();
        return;
      }
      if (p && p.ch === ch && p.page > 0) {
        const el = root2.querySelector(".read-body");
        window.scrollTo(0, el.offsetTop + p.page / ctx2.pages * el.offsetHeight - window.innerHeight * 0.6);
      }
      if (!skipInitialSave) saveProgress();
    });
  }
  function mountPaperView(restoreAnchor) {
    let fellBack = false;
    const fallbackToDefault = (_err, liveAnchor) => {
      if (fellBack || ctx2 !== myCtx) return;
      fellBack = true;
      const curAnchor = (ctx2.paper && typeof ctx2.paper.getAnchor === "function" ? ctx2.paper.getAnchor() : null) || liveAnchor || restoreAnchor || null;
      modeCleanup();
      toast("纸书排版异常，已自动退回默认阅读页");
      mountDefaultView(curAnchor, { skipInitialSave: true });
    };
    try {
      ctx2.paper = mountPaperReader({
        // 用 ctx 里的正文：纸书原地换过章、再切模式/兜底时，拿到的是当前章不是首章
        root: root2,
        slug,
        ch,
        book: book2,
        paras: ctx2.paras,
        figs: ctx2.figs,
        mediaP,
        query,
        heading,
        chapLabel: chapLabelStr,
        initialAnchor: restoreAnchor || null,
        goChapter,
        onSaveProgress: persistProgress,
        onOpenSettings: openSettings,
        onOpenToc: openTocSheet,
        onOpenPanelSheet: openPanelSheet,
        onFallback: fallbackToDefault,
        loadChapter: loadChapterData,
        onChapterChange: onPaperChapterChange
      });
      modeCleanup = () => {
        if (myCtx.paper) {
          myCtx.paper.dispose();
          myCtx.paper = null;
        }
      };
    } catch (err) {
      console.warn("[纸书模式] 启动失败，自动退回默认阅读页：", err);
      fallbackToDefault();
    }
  }
  function onPageStyleSwitch(e) {
    if (ctx2 !== myCtx || !e.detail || e.detail.id !== "pageStyle") return;
    const toPaper = e.detail.value === "paper";
    if (toPaper === !!ctx2.paper) return;
    const anchor = ctx2.paper ? ctx2.paper.getAnchor() : currentDefaultAnchor();
    modeCleanup();
    if (toPaper) mountPaperView(anchor);
    else mountDefaultView(anchor);
  }
  window.addEventListener("nook:settings", onPageStyleSwitch);
  if (getSettings().pageStyle === "paper") mountPaperView(null);
  else mountDefaultView(null);
  ctx2.dispose = () => {
    window.removeEventListener("nook:settings", onPageStyleSwitch);
    modeCleanup();
    document.body.classList.remove("in-paper-reader");
    closeSheet();
    ctx2 = null;
  };
  if (!annosReady) annosP.then((loaded) => {
    if (!loaded || ctx2 !== myCtx) return;
    if (ctx2.paper) {
      ctx2.paper.refreshAnnotations();
      if (query.a) ctx2.paper.jumpToAnno(ch, query.a);
    } else {
      refreshAfterChange();
      if (query.a) flashMark(query.a);
    }
  });
}

// app/web/js/topics.js?v=v2
var CAD = { daily: "日更", alternate: "隔日", free: "随缘" };
function claimLine(actor, c) {
  const who = person(actor).name;
  const published = Number(c.published_count) || 0;
  if (c.former) {
    const done = published ? `《${esc(c.title)}》 · 已上架 ${published} 章` : "未完成";
    return `<div class="t-claim former" style="opacity:.55"><b>${esc(who)}</b><span>历史认领 · ${done}</span></div>`;
  }
  const state2 = published ? c.status === "completed" ? `《${esc(c.title)}》 · 已上架` : `《${esc(c.title)}》 · 连载中 · 已上架 ${published} 章` : "写作中 · 内容仅作者可见";
  return `<div class="t-claim"><b>${esc(who)}</b><span>${state2}${c.cadence ? " · " + (CAD[c.cadence] || esc(c.cadence)) : ""}</span></div>`;
}
function topicState(t) {
  if (t && ["open", "active", "fulfilled"].includes(t.status)) return t.status;
  return Object.keys(t && t.claims || {}).length ? "active" : "open";
}
var STATE_LABEL = { open: "待认领", active: "已有回应", fulfilled: "都写完了" };
function topicHtml(t) {
  const claims = Object.entries(t.claims || {});
  return `<article class="topic-item paper-grain">
    <div class="t-meta">${STATE_LABEL[topicState(t)]}${t.created_at ? "　·　" + esc(t.created_at) : ""}</div>
    <div class="t-prompt">${esc(String(t.prompt || ""))}</div>
    ${claims.map(([a, c]) => claimLine(a, c)).join("")}
  </article>`;
}
function topicsCardHtml() {
  return `<section class="add-card add-topics" id="add-topics" data-block="topics">
    <div class="add-head"><h2>请他们写</h2><span class="note">选题信箱</span></div>
    <p class="add-desc">丢下一颗种子：一个画面、一句台词或想看的设定，剩下的交给写故事的人。</p>
    <div class="add-input"><textarea class="topic-ta" id="prompt" maxlength="4000" placeholder="今天想看一个关于……的故事"></textarea></div>
    <div class="add-action"><button type="button" class="btn-primary" id="send">投进信箱</button></div>
    <div class="add-rest">
      <div class="topic-sub-bar"><span>等待回应</span><span id="waiting-n"></span></div>
      <div id="waiting" class="topic-list"></div>
      <details class="answered" id="answered" open hidden><summary class="topic-sub-bar"><span>已有回应</span><span id="answered-n"></span></summary><div id="claimed" class="topic-list"></div></details>
    </div>
  </section>`;
}
async function mountTopics(card) {
  const $ = (sel) => card.querySelector(sel);
  const load = async () => {
    let list = [];
    try {
      list = await api.topics();
    } catch (e) {
      $("#waiting").innerHTML = `<div class="none">信箱打不开（${esc(e.message)}）</div>`;
      return;
    }
    const waiting = list.filter((t) => topicState(t) === "open");
    const answered = list.filter((t) => topicState(t) !== "open");
    $("#waiting").innerHTML = waiting.length ? waiting.map(topicHtml).join("") : `<div class="none">暂时没有等待认领的种子。</div>`;
    $("#waiting-n").textContent = String(waiting.length);
    $("#claimed").innerHTML = answered.map(topicHtml).join("");
    $("#answered").hidden = !answered.length;
    $("#answered-n").textContent = String(answered.length);
  };
  const ta = $("#prompt"), btn = $("#send");
  btn.addEventListener("click", async () => {
    const prompt = ta.value.trim();
    if (!prompt) {
      ta.focus();
      toast("先写点什么");
      return;
    }
    btn.disabled = true;
    try {
      await api.createTopic(prompt);
      ta.value = "";
      toast("已经投进信箱");
      await load();
    } catch (e) {
      toast(e.status === 401 ? "现在不能投：需要主人身份，请先登录" : `没放进去（${e.message}）`);
    } finally {
      btn.disabled = false;
    }
  });
  await load();
}

// app/web/js/upload.js?v=v2
function uploadCardHtml() {
  return `<section class="add-card add-upload" id="add-upload" data-block="upload">
    <div class="add-head"><h2>自己传</h2><span class="note">上传 txt</span></div>
    <p class="add-desc">只收 .txt；章节按「第N章」一类的标题自动切分，入库后放进书架「导入的书」。</p>
    <div class="add-input">
      <div id="gate" class="gate-box">看看这台机器能不能传…</div>
      <label class="drop" id="drop" hidden>
        <input type="file" id="file" accept=".txt,text/plain" hidden>
        <span class="drop-main" id="drop-text">点这里选一个 txt，或把文件拖进来</span>
        <span class="drop-sub">入库后自动进入「导入的书」，默认与纸书模式都能读</span>
      </label>
    </div>
    <div class="add-action" id="form" hidden>
      <button type="button" class="btn-primary" id="go" disabled>传上去</button>
      <div class="hint" id="st"></div>
    </div>
  </section>`;
}
async function mountUpload(card) {
  const $ = (sel) => card.querySelector(sel);
  const gate = $("#gate"), form = $("#form"), drop = $("#drop");
  const ok = await api.uploadAvailable();
  if (!card.isConnected) return;
  if (!ok) {
    gate.outerHTML = `<div class="locked-box paper-grain"><div class="lk-title">上传现在锁着</div>
      <div class="lk-text">上传需要主人会话；匿名访问保持只读。</div></div>`;
    return;
  }
  gate.hidden = true;
  drop.hidden = false;
  form.hidden = false;
  drop.classList.add("paper-grain");
  const input = $("#file"), go = $("#go"), st = $("#st"), dropText = $("#drop-text");
  let file = null;
  const pick = (f) => {
    if (!f) return;
    if (!/\.txt$/i.test(f.name)) {
      toast("只收 .txt");
      return;
    }
    file = f;
    dropText.textContent = `${f.name}（${(f.size / 1024).toFixed(0)} KB）`;
    go.disabled = false;
  };
  input.addEventListener("change", () => pick(input.files[0]));
  drop.addEventListener("dragover", (e) => {
    e.preventDefault();
    drop.classList.add("over");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    pick(e.dataTransfer.files[0]);
  });
  go.addEventListener("click", async () => {
    if (!file) return;
    go.disabled = true;
    st.textContent = "上传中…";
    try {
      const j = await api.upload(file);
      if (!j.ok) {
        st.textContent = `✗ ${j.error || "没传上"}`;
        go.disabled = false;
        return;
      }
      st.innerHTML = `✓ 已入库：《${esc(j.title)}》，${j.count} 章　<a href="#/book/${encodeURIComponent(j.slug)}">去看看 →</a>`;
      file = null;
      dropText.textContent = "再传一本？";
      input.value = "";
      await loadAll(true);
    } catch (e) {
      st.textContent = e.status === 401 ? "✗ 上传锁着：需要主人身份，请先登录" : `✗ 没传上（${e.message}）`;
      go.disabled = false;
    }
  });
}

// app/web/js/add.js?v=v2
async function renderAdd(root2, focus = null) {
  root2.innerHTML = `
    <div class="page-wide add-page">
      <div class="page-head"><div><h1>添书</h1>
        <div class="sub">给书架添一本书：丢颗种子请他们写，或者自己传一本。</div></div></div>
      <div class="add-grid">${topicsCardHtml()}${uploadCardHtml()}</div>
    </div>`;
  const topics = root2.querySelector("#add-topics");
  const upload = root2.querySelector("#add-upload");
  const target = focus === "topics" ? topics : focus === "upload" ? upload : null;
  const settle = () => {
    if (target && target.isConnected) target.scrollIntoView({ block: "start" });
  };
  settle();
  await Promise.all([mountTopics(topics), mountUpload(upload)]);
  settle();
}

// app/web/js/pending.js?v=v2
function whoLine(a) {
  if (!("notify" in a) || a.notify === null || a.notify === void 0) return "老规矩：三个人都看得到";
  if (!a.notify.length) return "只收藏，没点名（不催）";
  return "点名了 " + a.notify.map((k) => person(k).name).join("、");
}
function owedCount(list) {
  return list.filter((a) => !(Array.isArray(a.notify) && !a.notify.length)).length;
}
function cardHtml(a, book2) {
  const kind = annoKind(a);
  const chapterTitle = book2 && book2.chapters[a.chapter] ? book2.chapters[a.chapter] : chapterLabel(a.chapter);
  const only = Array.isArray(a.notify) && !a.notify.length;
  return `<article class="p-card paper-grain${only ? " only-collect" : ""}" data-slug="${esc(a.book)}" data-ch="${a.chapter}" data-id="${esc(a.id)}">
    <div>
      <div class="p-who">${avatar("user")}${esc(person("user").name)} 的${kind === "thought" ? "想法" : "划线"}　·　${esc(chapterTitle)}　·　${esc(a.ts || "")}</div>
      <div class="p-quote">${esc(a.anchor)}</div>
      ${a.note ? `<div class="p-note">${esc(a.note)}</div>` : ""}
    </div>
    <div class="p-jump"><span>${esc(whoLine(a))}</span><span class="go">去正文 →</span></div>
  </article>`;
}
async function renderPending(root2) {
  root2.innerHTML = `<div class="loading label">翻账本中…</div>`;
  const [list] = await Promise.all([api.pending().catch(() => null), loadAll()]);
  if (!list) {
    root2.innerHTML = `<div class="err">待看列表读不出来。<a href="#/">← 回书架</a></div>`;
    return;
  }
  const byBook = /* @__PURE__ */ new Map();
  for (const a of list) {
    if (!byBook.has(a.book)) byBook.set(a.book, []);
    byBook.get(a.book).push(a);
  }
  const groups = [...byBook.entries()].map(([slug, items]) => {
    const book2 = store.books.find((b) => b.slug === slug);
    items.sort((x, y) => x.chapter - y.chapter || String(x.ts || "").localeCompare(String(y.ts || "")));
    const name = `${esc(book2 ? book2.title : slug)}${book2 && book2.author ? "　·　" + esc(book2.author) + " 著" : ""}`;
    return `<details class="p-group"><summary><span class="sum-left">${name}</span><span class="sum-cnt">${items.length} 条</span></summary>
      <div class="p-grid">${items.map((a) => cardHtml(a, book2)).join("")}</div></details>`;
  }).join("");
  root2.innerHTML = `
    <div class="page-wide pending-page">
      <div class="page-head"><div><h1>待看</h1>
        <div class="sub">你写了、我们还没回的批注，一共 <b>${owedCount(list)}</b> 条。</div></div></div>
      ${groups ? `<div class="pending-groups">${groups}</div>` : `<div class="none">账清了，没有欠你的。</div>`}
    </div>`;
  root2.querySelector(".pending-page").addEventListener("click", (e) => {
    const it = e.target.closest(".p-card[data-slug]");
    if (!it) return;
    location.hash = `#/read/${encodeURIComponent(it.dataset.slug)}/${it.dataset.ch}?a=${encodeURIComponent(it.dataset.id)}`;
  });
  return list;
}

// app/web/js/routes.js?v=v2
var NAV_OF = { book: "shelf", topics: "add", upload: "add" };
function parse(hash) {
  const raw = String(hash || "").replace(/^#/, "") || "/";
  const [path, qs = ""] = raw.split("?");
  const query = {};
  for (const kv of qs.split("&")) {
    if (!kv) continue;
    const [k, v = ""] = kv.split("=");
    query[decodeURIComponent(k)] = decodeURIComponent(v);
  }
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  return { parts, query };
}
function routeOf(parts) {
  const page = parts.length === 0 ? "shelf" : parts[0];
  const focus = page === "topics" || page === "upload" ? page : null;
  return { page, nav: NAV_OF[page] || page, focus };
}

// app/web/js/app.js
var root = document.getElementById("app");
var membersReady = api.members().then((data) => {
  configureAuth(data && data.auth);
  const people = applyMembers(data);
  renderHomeLink();
  return people;
}).catch(() => {
});
function renderHomeLink() {
  const tools = document.getElementById("navtools");
  if (!tools) return;
  tools.querySelector("a.home-link")?.remove();
  if (!SITE.homeLink) return;
  const a = document.createElement("a");
  a.className = "lobby home-link";
  a.setAttribute("href", SITE.homeLink.url);
  a.setAttribute("title", SITE.homeLink.label);
  const chev = document.createElement("span");
  chev.className = "chev";
  chev.textContent = "‹";
  a.append(chev, SITE.homeLink.label);
  tools.appendChild(a);
}
var seq = 0;
function syncThemeTag() {
  const tag = document.getElementById("themetag");
  if (tag) tag.textContent = THEME_LABELS[themeOf()];
}
var owedAt = 0;
function setOwedDot(n) {
  const dot = document.querySelector('#navlinks a[data-nav="pending"] .dot');
  if (dot) dot.hidden = !(n > 0);
}
function refreshOwedDot() {
  if (Date.now() - owedAt < 3e4) return;
  owedAt = Date.now();
  api.pending().then((list) => setOwedDot(owedCount(list))).catch(() => {
  });
}
async function route() {
  const my = ++seq;
  const isCurrent = () => my === seq;
  disposeReader();
  closeSheet();
  const { parts, query } = parse(location.hash);
  const { page, nav, focus } = routeOf(parts);
  document.body.dataset.route = page;
  document.querySelectorAll("#navlinks a[data-nav]").forEach((a) => {
    const on = a.dataset.nav === nav;
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  document.getElementById("navback").hidden = page !== "book";
  window.scrollTo(0, 0);
  try {
    await membersReady;
    if (!isCurrent()) return;
    if (parts.length === 0) await renderShelf(root, isCurrent);
    else if (parts[0] === "book" && parts[1]) await renderBook(root, parts[1], isCurrent);
    else if (parts[0] === "read" && parts[1]) await renderReader(root, parts[1], Number(parts[2] || 0), query, isCurrent);
    else if (parts[0] === "pending") {
      const list = await renderPending(root);
      if (list) setOwedDot(owedCount(list));
    } else if (page === "add" || focus) await renderAdd(root, focus);
    else root.innerHTML = `<div class="err">没有这一页。<a href="#/">← 回书架</a></div>`;
    if (page !== "read") setTimeout(refreshOwedDot, 400);
  } catch (e) {
    if (my !== seq) return;
    root.innerHTML = `<div class="err">页面打不开：${String(e && e.message || e).replace(/</g, "&lt;")}<br>刷新一下，或者先回 <a href="/">旧版页面</a>。</div>`;
  }
}
document.getElementById("navgear").addEventListener("click", openSettings);
window.addEventListener("nook:settings", syncThemeTag);
syncThemeTag();
window.addEventListener("hashchange", route);
route();
