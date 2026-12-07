// 阅读设置（返修一，9/28；纸书模式接入，12/4；全站四套主题，12/6）：按"分区 → 选项"扩展，
// 改动落到 <html> 的 data-* 并派发 nook:settings 事件。
// 12/6 重设计 v2：「页面风格 × 明暗」= 四套主题，书架/书详情/待看/添书/顶栏全跟着走（<html data-theme>，见 theme.css）。
//   纸书的明暗沿用原来的 paperTheme；默认风格新增 defaultTheme（原来没有夜间），两个风格各记各的明暗，
//   所以老用户升级后看到的还是原来那一套。顶栏 ⚙ 和阅读页 ⚙ 打开的是同一个面板。
import { openSheet } from "./sheet.js?v=v1";

const KEY = "nook_v2_settings";
const DEFAULTS = { fontSize: "m", pageStyle: "default", paperTheme: "day", defaultTheme: "day", flipSound: "on" };

export const SECTIONS = [
  {
    id: "fontSize", label: "字号", type: "choice",
    options: [["s", "小"], ["m", "中"], ["l", "大"], ["xl", "特大"]],
  },
  {
    id: "pageStyle", label: "页面风格", type: "choice",
    options: [["default", "默认"], ["paper", "纸书"]],
  },
  {
    id: "defaultTheme", label: "明暗", type: "choice", onlyWhen: { pageStyle: "default" },
    options: [["day", "日间"], ["night", "夜间"]],
  },
  {
    id: "paperTheme", label: "明暗", type: "choice", onlyWhen: { pageStyle: "paper" },
    options: [["day", "日间"], ["night", "夜间"]],
  },
  {
    id: "flipSound", label: "翻页声", type: "choice", onlyWhen: { pageStyle: "paper" },
    options: [["on", "开"], ["off", "关"]],
  },
];

export function getSettings() {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch (e) { return { ...DEFAULTS }; }
}

export function setSetting(id, value) {
  const prev = getSettings();
  const next = { ...prev, [id]: value };
  try { localStorage.setItem(KEY, JSON.stringify(next)); } catch (e) { /* 隐私模式：只在本次生效 */ }
  apply(next);
  if (typeof window !== "undefined" && typeof CustomEvent === "function") {
    window.dispatchEvent(new CustomEvent("nook:settings", { detail: { id, value, prev, settings: next } }));
  }
  return next;
}

/** 四套主题名：default-day / default-night / paper-day / paper-night（boot.js 首帧用同一口径） */
export function themeOf(settings = getSettings()) {
  const paper = settings.pageStyle === "paper";
  const night = (paper ? settings.paperTheme : settings.defaultTheme) === "night";
  return `${paper ? "paper" : "default"}-${night ? "night" : "day"}`;
}

export const THEME_LABELS = { "default-day": "默认 · 日间", "default-night": "默认 · 夜间", "paper-day": "纸书 · 日间", "paper-night": "纸书 · 夜间" };

/** 落到 <html data-font-size / data-theme>；纸书模式另写 data-page-style / data-paper-theme（纸书阅读页的样式口径不变） */
export function apply(settings = getSettings()) {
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

export function openSettings() {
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
    const b = e.target.closest(".opt[data-v]"); if (!b) return;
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
