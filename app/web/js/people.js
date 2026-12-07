// 成员表：人名、简称、人色、通知对象、作者反查全部来自后端 GET /api/members（config.json 的 members 段）。
// 代码里不写死任何成员。"user" 是主人（人类读者）在前端的固定键，其余键是 AI 成员 id。
// PEOPLE / NOTIFY_CHOICES 是可变的同一份对象：applyMembers() 原地更新，各模块的 import 绑定随之生效。
const FALLBACK_COLOR = "rgba(28,28,28,.4)";
const HEX_RE = /^#[0-9a-f]{6}$/i;

// 无原型对象：成员 id / 展示名来自数据，查 "constructor" 之类不会撞上 Object 原型
export const PEOPLE = Object.assign(Object.create(null), { user: { name: "我", short: "我", color: "#f4813b" } });
// 后端 notify 只收成员 id + family；顺序 = 成员表配置顺序
export const NOTIFY_CHOICES = [];
// meta.author 存的是成员展示名，反查 actor
const AUTHOR_NAMES = Object.create(null);
// 主人身份：后端下发的主人 id（当前 + 历史）与「当前访问者能不能管理」；前端不写死任何 id
const OWNER_IDS = new Set();
const VIEWER = { canManage: false };
// 站点外观：站名、（可选的）顶栏返回链接、（可选的）自定义翻页音效，来自后端 /api/members 的 site 段
// （config.json 的 site_name / home_link / flip_sound_url）
export const DEFAULT_SITE_NAME = "读书角";
export const SITE = { name: DEFAULT_SITE_NAME, homeLink: null, flipSoundURL: "" };

/** 返回链接只认 http/https 绝对地址或以单个 / 开头的本站路径；其余（javascript:、//host、带空白/控制符/反斜杠）一律 null */
export function safeLinkURL(url) {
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
  SITE.flipSoundURL = sound && sound.startsWith("/") ? sound : ""; // 只收本站路径
}

function cleanPerson(raw, fallbackName) {
  const name = String((raw && raw.name) || fallbackName || "").trim() || "·";
  const short = String((raw && raw.short) || name[0] || "·");
  const color = raw && HEX_RE.test(String(raw.color)) ? raw.color : FALLBACK_COLOR;
  return { name, short, color };
}

/** 用后端成员表（{owner, agents:[{id,name,short,color}]}）原地刷新 PEOPLE / NOTIFY_CHOICES / 作者反查 */
export function applyMembers(data) {
  const agents = Array.isArray(data && data.agents) ? data.agents : [];
  for (const k of Object.keys(PEOPLE)) delete PEOPLE[k];
  for (const k of Object.keys(AUTHOR_NAMES)) delete AUTHOR_NAMES[k];
  NOTIFY_CHOICES.length = 0;
  OWNER_IDS.clear();
  const ownerIds = data && data.owner && Array.isArray(data.owner.ids) ? data.owner.ids : [];
  for (const id of ownerIds) if (typeof id === "string" && id) OWNER_IDS.add(id);
  VIEWER.canManage = !!(data && data.viewer && data.viewer.can_manage === true);
  for (const a of agents) {
    const id = String((a && a.id) || "");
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

/* ---------- 主人色在四套主题里的小字色（新章胶囊、「给你的 N」） ----------
 * 主人色是配置项，任意颜色都可能，所以字色不在 theme.css 写死：把主人色往黑（浅底两套）/ 往白（深底两套）
 * 一档一档地混，直到对最不利的那块底色对比度 ≥ 4.5:1。底色取 theme.css 浅色主题里最深的一块、深色主题里最浅的一块
 * （tests/theme-contrast.test.mjs 核对这两个值与 theme.css 一致）。 */
export const OWNER_INK_GROUNDS = { light: "#EAE3D6", dark: "#322D27" };

function rgbOf(hex) {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex));
  return m ? [1, 2, 3].map((i) => parseInt(m[i], 16)) : null;
}

function luminance(rgb) {
  return rgb.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; })
    .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
}

/** WCAG 对比度（两个 #rrggbb） */
export function contrastRatio(a, b) {
  const [x, y] = [luminance(rgbOf(a)), luminance(rgbOf(b))].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

/** 把 hex 往 toward（"black" | "white"）混，直到对 ground 的对比度 ≥ target；返回 #rrggbb */
export function inkOn(hex, ground, toward, target = 4.5) {
  const c = rgbOf(hex) || [0, 0, 0];
  const t = toward === "white" ? [255, 255, 255] : [0, 0, 0];
  for (let k = 0; k <= 20; k++) {
    const mixed = c.map((v, i) => Math.round(v + (t[i] - v) * k / 20));
    const out = "#" + mixed.map((v) => v.toString(16).padStart(2, "0")).join("");
    if (contrastRatio(out, ground) >= target) return out;
  }
  return toward === "white" ? "#ffffff" : "#000000";
}

/** 写到 <html> 上的主人色 token：原色、浅底小字色、深底小字色、淡底色 */
export function ownerTokens(color) {
  const rgb = rgbOf(color);
  if (!rgb) return { "--owner": color };
  return {
    "--owner": color,
    // 目标 4.8 而不是正好 4.5：给胶囊下面那层 --owner-soft 淡底留一点余量
    "--owner-ink-light": inkOn(color, OWNER_INK_GROUNDS.light, "black", 4.8),
    "--owner-ink-dark": inkOn(color, OWNER_INK_GROUNDS.dark, "white", 4.8),
    "--owner-soft": `rgba(${rgb.join(", ")}, .07)`,
  };
}

/** 图例顺序：主人在前，成员按配置顺序 */
export function legendKeys() {
  return ["user", ...NOTIFY_CHOICES];
}

export function legendHtml(keys = legendKeys()) {
  return keys.map((k) => { const p = person(k); return `<span><i style="background:${p.color}"></i>${esc(p.name)}</span>`; }).join("");
}

// 不在当前成员表里的 id（成员已被移出配置）：中性回落，不猜名字
export const FORMER_MEMBER = "已不在成员表";

export function person(key) {
  return PEOPLE[key] || { name: FORMER_MEMBER, short: "·", color: FALLBACK_COLOR };
}

/** 这条批注是不是主人的、当前访问者能不能编辑/删除它：都由后端下发的身份信息决定 */
export function canManageAnnotation(anno) {
  return VIEWER.canManage && !!anno && typeof anno.owner === "string" && OWNER_IDS.has(anno.owner);
}

/**
 * 书的作者 actor：优先用后端给的 author_id（成员 id，改名不受影响）；
 * author_id 存在但已不在成员表 → null（不再按名字猜到别人头上）；没有 author_id 的旧书按展示名反查。
 * 兼容旧调用：传字符串时当展示名。
 */
export function authorActor(book) {
  if (book && typeof book === "object") {
    if (typeof book.author_id === "string" && book.author_id) {
      return book.author_id !== "user" && NOTIFY_CHOICES.includes(book.author_id) ? book.author_id : null;
    }
    return AUTHOR_NAMES[String(book.author || "").trim()] || null;
  }
  return AUTHOR_NAMES[String(book || "").trim()] || null;
}

export function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

export function avatar(key) {
  const p = person(key);
  return `<i class="avatar" style="background:${p.color}">${esc(p.short)}</i>`;
}

export function chapterLabel(idx) {
  const cn = "一二三四五六七八九十";
  const n = idx + 1;
  if (n <= 10) return `第${cn[n - 1]}章`;
  if (n < 20) return `第十${cn[n - 11]}章`;
  return `第${n}章`;
}

// 章节标题在 meta.chapters 里常自带"第1章 xxx"，页面顶部已标序号时去掉前缀
export function stripChapterNo(title) {
  return String(title || "").replace(/^第\s*[0-9一二三四五六七八九十百]+\s*[章节部分回]\s*/, "").trim() || title;
}

let toastTimer = 0;
export function toast(msg) {
  let el = document.querySelector(".toast");
  if (!el) { el = document.createElement("div"); el.className = "toast"; document.body.appendChild(el); }
  el.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), 2400);
}
