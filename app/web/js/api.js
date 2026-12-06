// 后端接口封装（只用现役接口）
import { apiFetch, APP_BASE } from "./runtime.js?v=v1";
const JSON_HEADERS = { "Content-Type": "application/json" };

async function get(path) {
  const r = await apiFetch(path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}
async function post(path, body) {
  const r = await apiFetch(path, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) throw Object.assign(new Error((data && data.error) || `${r.status}`), { status: r.status, data });
  return data;
}
const enc = encodeURIComponent;

// 进度/书架状态存失败不静默吞：同一种失败一次只提示一回，存成功就清掉。
let lastSaveNote = "";
function saveNote(msg, needLogin) {
  let el = document.querySelector(".save-note");
  if (!el) { el = document.createElement("div"); el.className = "save-note"; document.body.appendChild(el); }
  // 会话过期：重新打开本站入口，由登录页（或前面的网关）重新确认身份
  el.innerHTML = `<span></span>${needLogin ? `<a href="${APP_BASE}/">重新登录</a>` : ""}<button type="button" aria-label="关掉">×</button>`;
  el.querySelector("span").textContent = msg;
  el.querySelector("button").onclick = () => el.remove();
}
/** 存东西的请求：成功返回数据；失败按 401/403/网络给一条常驻提示，返回 null（调用方只在非 null 时更新本地） */
async function save(path, body) {
  try {
    const data = await post(path, body);
    if (lastSaveNote) { lastSaveNote = ""; document.querySelector(".save-note")?.remove(); }
    return data || {};
  } catch (err) {
    const s = err && err.status;
    const msg = s === 401 ? "主人身份未确认，进度没存上"
      : s === 403 ? "没有保存权限，进度没存上"
      : s ? `进度没存上（${s}）` : "网络断了，进度没存上";
    if (msg !== lastSaveNote) { lastSaveNote = msg; saveNote(msg, s === 401); }
    return null;
  }
}

export const api = {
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
    try { return await get(`annotations/${enc(slug)}/prefs`); } catch (e) { return { default_notify: [], source: "none" }; }
  },
  addAnnotation: (slug, idx, payload) => post(`annotations/${enc(slug)}/${idx}`, payload),
  saveProgress: (slug, ch, page) => save("progress", { slug, ch, page, mode: 2 }),
  setLibrary: (slug, status) => save("library", { slug, status }),
  pending: () => get("pending"),
  createTopic: (prompt) => post("topics", { prompt }),
  updateAnnotation: async (slug, idx, id, note) => {
    const r = await apiFetch(`annotations/${enc(slug)}/${idx}?id=${enc(id)}`, {
      method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ note }),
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
    try { const r = await apiFetch("upload", { method: "POST", body: "" }); return r.ok; } catch (e) { return false; }
  },
  upload: async (file) => {
    const r = await apiFetch("upload", { method: "POST", headers: { "X-Filename": encodeURIComponent(file.name) }, body: file });
    let data = null; try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) throw Object.assign(new Error((data && data.error) || `${r.status}`), { status: r.status });
    return data;
  },
  /** 一本书全部章节的批注：[{ch, annos}]，每章一格；后来一次请求，失败整本按空处理 */
  bookAnnotations: async (book) => {
    const got = await get(`annotations/${enc(book.slug)}`).catch(() => []);
    const byCh = new Map((Array.isArray(got) ? got : []).map((x) => [x.ch, x.annos]));
    return book.chapters.map((_, ch) => {
      const annos = byCh.get(ch);
      return { ch, annos: Array.isArray(annos) ? annos : [] };
    });
  },
};
