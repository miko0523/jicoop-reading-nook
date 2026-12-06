// 入口：hash 路由。#/ 书架 · #/book/<slug> 书页 · #/read/<slug>/<ch>[?a=<id>&panel=highlight|thought] 阅读
// #/pending 待看（追债） · #/topics 选题信箱 · #/upload 上传书
import { renderShelf } from "./shelf.js?v=v1";
import { renderBook } from "./book.js?v=v1";
import { disposeReader, renderReader } from "./reader.js?v=v1";
import { renderTopics } from "./topics.js?v=v1";
import { renderUpload } from "./upload.js?v=v1";
import { renderPending } from "./pending.js?v=v1";
import { closeSheet } from "./sheet.js?v=v1";
import { api } from "./api.js?v=v1";
import { SITE, applyMembers } from "./people.js?v=v1";
import { configureAuth } from "./runtime.js?v=v1";

const root = document.getElementById("app");
// 成员表（人名/人色/图例/通知对象）与访问者身份（能否编辑/删除、CSRF 头名）先到位再渲染第一页；
// 拿不到就按「只有主人、不能管理」渲染，不挡读书
const membersReady = api.members().then((data) => {
  configureAuth(data && data.auth);
  const people = applyMembers(data);
  renderHomeLink();
  return people;
}).catch(() => {});

// 顶栏右上角的返回链接：只有配置了 home_link 才出现；地址已经过 safeLinkURL，文字走 textContent
function renderHomeLink() {
  const nav = document.getElementById("navlinks");
  if (!nav) return;
  nav.querySelector("a.home-link")?.remove();
  if (!SITE.homeLink) return;
  const a = document.createElement("a");
  a.className = "home-link";
  a.setAttribute("href", SITE.homeLink.url);
  a.setAttribute("title", SITE.homeLink.label);
  a.textContent = SITE.homeLink.label;
  nav.appendChild(a);
}
let seq = 0;

function parse() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs = ""] = raw.split("?");
  const query = {};
  for (const kv of qs.split("&")) { if (!kv) continue; const [k, v = ""] = kv.split("="); query[decodeURIComponent(k)] = decodeURIComponent(v); }
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  return { parts, query };
}

async function route() {
  const my = ++seq;
  const isCurrent = () => my === seq;
  disposeReader();
  closeSheet();
  const { parts, query } = parse();
  const page = parts.length === 0 ? "shelf" : parts[0];
  document.querySelectorAll("#navlinks a[data-nav]").forEach((a) => a.classList.toggle("on", a.dataset.nav === page));
  window.scrollTo(0, 0);
  try {
    await membersReady;
    if (!isCurrent()) return;
    if (parts.length === 0) await renderShelf(root, isCurrent);
    else if (parts[0] === "book" && parts[1]) await renderBook(root, parts[1], isCurrent);
    else if (parts[0] === "read" && parts[1]) await renderReader(root, parts[1], Number(parts[2] || 0), query, isCurrent);
    else if (parts[0] === "pending") await renderPending(root);
    else if (parts[0] === "topics") await renderTopics(root);
    else if (parts[0] === "upload") await renderUpload(root);
    else root.innerHTML = `<div class="err">没有这一页。<a href="#/">← 回书架</a></div>`;
  } catch (e) {
    if (my !== seq) return;
    root.innerHTML = `<div class="err">页面打不开：${String(e && e.message || e).replace(/</g, "&lt;")}<br>刷新一下，或者先回 <a href="/">旧版页面</a>。</div>`;
  }
}

window.addEventListener("hashchange", route);
route();
