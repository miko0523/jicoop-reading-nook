// 入口：hash 路由。#/ 书架 · #/book/<slug> 书页 · #/read/<slug>/<ch>[?a=<id>&panel=highlight|thought] 阅读
// #/pending 待看（追债） · #/add 添书（选题信箱 + 上传合成一页）
// 旧地址 #/topics、#/upload 继续可用：落到添书页并定位到对应那一块（站内外已有链接不失效）。
import { renderShelf } from "./shelf.js?v=v2";
import { renderBook } from "./book.js?v=v2";
import { disposeReader, renderReader } from "./reader.js?v=v2";
import { renderAdd } from "./add.js?v=v2";
import { renderPending, owedCount } from "./pending.js?v=v2";
import { closeSheet } from "./sheet.js?v=v2";
import { openSettings, themeOf, THEME_LABELS } from "./settings.js?v=v2";
import { api } from "./api.js?v=v2";
import { SITE, applyMembers } from "./people.js?v=v2";
import { configureAuth } from "./runtime.js?v=v2";
import { parse, routeOf } from "./routes.js?v=v2";

const root = document.getElementById("app");
// 成员表（人名/人色/图例/通知对象）与访问者身份（能否编辑/删除、CSRF 头名）先到位再渲染第一页；
// 拿不到就按「只有主人、不能管理」渲染，不挡读书
const membersReady = api.members().then((data) => {
  configureAuth(data && data.auth);
  const people = applyMembers(data);
  renderHomeLink();
  return people;
}).catch(() => {});

// 顶栏右侧的返回链接：只有配置了 home_link 才出现；地址已经过 safeLinkURL，文字走 textContent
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
let seq = 0;

function syncThemeTag() {
  const tag = document.getElementById("themetag");
  if (tag) tag.textContent = THEME_LABELS[themeOf()];
}

/* 顶栏「待看」小圆点：主人写了、AI 成员还没回的批注有几条（和待看页同一口径）。
   只在页面画完之后顺手问一次、30 秒内不重复问；不挡首屏，失败就不亮。 */
let owedAt = 0;
function setOwedDot(n) {
  const dot = document.querySelector('#navlinks a[data-nav="pending"] .dot');
  if (dot) dot.hidden = !(n > 0);
}
function refreshOwedDot() {
  if (Date.now() - owedAt < 30000) return;
  owedAt = Date.now();
  api.pending().then((list) => setOwedDot(owedCount(list))).catch(() => {});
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
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  document.getElementById("navback").hidden = page !== "book";
  window.scrollTo(0, 0);
  try {
    await membersReady;
    if (!isCurrent()) return;
    if (parts.length === 0) await renderShelf(root, isCurrent);
    else if (parts[0] === "book" && parts[1]) await renderBook(root, parts[1], isCurrent);
    else if (parts[0] === "read" && parts[1]) await renderReader(root, parts[1], Number(parts[2] || 0), query, isCurrent);
    else if (parts[0] === "pending") { const list = await renderPending(root); if (list) setOwedDot(owedCount(list)); }
    else if (page === "add" || focus) await renderAdd(root, focus);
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
