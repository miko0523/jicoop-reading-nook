// 视觉第二版：顶栏三格（书架 · 待看 · 添书）、旧地址 #/topics #/upload 落到添书页对应那一块、
// 返回链接仍由配置（home_link）决定、设置面板能切到四套主题（默认风格新增夜间，两种风格各记各的明暗）。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const read = (p) => readFileSync(new URL(`../app/web/${p}`, import.meta.url), "utf8");
const routesSrc = read("js/routes.js").replace(/^export /gm, "");
const routes = vm.createContext({});
vm.runInContext(routesSrc, routes);

test("old topic/upload addresses land on the add page, focused on their block; nav highlights 添书", () => {
  const r = (hash) => JSON.parse(JSON.stringify(routes.routeOf(routes.parse(hash).parts)));
  assert.deepEqual(r("#/topics"), { page: "topics", nav: "add", focus: "topics" });
  assert.deepEqual(r("#/upload"), { page: "upload", nav: "add", focus: "upload" });
  assert.deepEqual(r("#/add"), { page: "add", nav: "add", focus: null });
  assert.deepEqual(r("#/"), { page: "shelf", nav: "shelf", focus: null });
  assert.deepEqual(r(""), { page: "shelf", nav: "shelf", focus: null });
  assert.deepEqual(r("#/book/%E4%BA%AD"), { page: "book", nav: "shelf", focus: null });
  assert.deepEqual(r("#/pending"), { page: "pending", nav: "pending", focus: null });
  const q = routes.parse("#/read/a%20b/3?a=x1&panel=thought");
  assert.deepEqual(JSON.parse(JSON.stringify(q)), { parts: ["read", "a b", "3"], query: { a: "x1", panel: "thought" } });
});

test("app.js routes the three add entries to one renderer and still knows every page", () => {
  const app = read("js/app.js");
  assert.match(app, /page === "add" \|\| focus\) await renderAdd\(root, focus\)/);
  for (const p of ["renderShelf", "renderBook", "renderReader", "renderPending"]) assert.ok(app.includes(p), p);
  // 成员表先到位再渲染第一页（公开版的成员配置机制不变）
  assert.match(app, /await membersReady;/);
});

test("the nav has exactly three items and the gear; the site name and return link stay configurable", () => {
  const html = read("index.html");
  const nav = /<nav class="links" id="navlinks"[^>]*>([\s\S]*?)<\/nav>/.exec(html)[1];
  const links = [...nav.matchAll(/<a href="([^"]+)" data-nav="([^"]+)">([^<]+)/g)].map((m) => [m[1], m[2], m[3]]);
  assert.deepEqual(links, [["#/", "shelf", "书架"], ["#/pending", "pending", "待看"], ["#/add", "add", "添书"]]);
  assert.match(html, /<button type="button" class="nav-gear" id="navgear"/);
  assert.match(html, /<a class="nav-back" id="navback" href="#\/" hidden>/);
  assert.match(html, /<header class="nav" id="nav">/); // 纸书阅读页靠 #nav 藏顶栏
  assert.match(html, /<a class="brand serif" href="#\/">__SITE_NAME__<\/a>/);
  assert.match(html, /<title>__SITE_NAME__<\/title>/);
  // 返回链接不写死在页面里：只有配置了 home_link，app.js 才把它加进 #navtools
  assert.doesNotMatch(html, /class="lobby/);
  assert.match(html, /<div class="nav-tools" id="navtools">/);
  const app = read("js/app.js");
  assert.match(app, /if \(!SITE\.homeLink\) return;/);
  assert.match(app, /getElementById\("navtools"\)/);
});

test("settings: a 明暗 row for each style; themeOf covers the four themes", () => {
  const src = read("js/settings.js").replace(/^import .*;\n/gm, "").replace(/^export /gm, "").replace(/^apply\(\);\s*$/m, "");
  const ctx = vm.createContext({ localStorage: { getItem: () => null }, window: {}, document: {} });
  vm.runInContext(src, ctx);
  const rows = vm.runInContext("SECTIONS", ctx).filter((s) => s.label === "明暗").map((s) => [s.id, s.onlyWhen.pageStyle]);
  assert.deepEqual(JSON.parse(JSON.stringify(rows)), [["defaultTheme", "default"], ["paperTheme", "paper"]]);
  assert.equal(ctx.themeOf({ pageStyle: "default", defaultTheme: "day" }), "default-day");
  assert.equal(ctx.themeOf({ pageStyle: "default", defaultTheme: "night", paperTheme: "day" }), "default-night");
  assert.equal(ctx.themeOf({ pageStyle: "paper", paperTheme: "day", defaultTheme: "night" }), "paper-day");
  assert.equal(ctx.themeOf({ pageStyle: "paper", paperTheme: "night" }), "paper-night");
  assert.deepEqual(Object.keys(vm.runInContext("THEME_LABELS", ctx)), ["default-day", "default-night", "paper-day", "paper-night"]);
});

test("theme.css defines the four room colours and keeps the grain off the room", () => {
  const css = read("css/theme.css");
  const bg = (sel) => new RegExp(`${sel.replace(/[[\]"]/g, "\\$&")}[^{]*\\{[^}]*--bg: (#[0-9A-F]{6});`).exec(css)?.[1];
  assert.equal(bg(':root[data-theme="default-day"]'), "#F9F8F6");
  assert.equal(bg(':root[data-theme="default-night"]'), "#161719");
  assert.equal(bg(':root[data-theme="paper-day"]'), "#EAE3D6");
  assert.equal(bg(':root[data-theme="paper-night"]'), "#231F1B");
  const base = read("css/base.css");
  assert.match(base, /body \{ background: var\(--bg\);/);
  assert.doesNotMatch(base + read("css/shelf.css") + read("css/pages.css"), /body[^{]*\{[^}]*grain/);
});

test("theme.css carries no per-member colour: members stay configurable", () => {
  const css = read("css/theme.css");
  // 只认主人色 token（由 people.js 按成员表写入）；不许出现按成员 id 写死的颜色变量或布面类
  const vars = new Set([...css.matchAll(/--([\w-]+):/g)].map((m) => m[1]));
  for (const v of vars) assert.ok(!/^(cat|gu|yue|ling|qi)(-|$)/.test(v), `--${v}`);
  const linen = [...css.matchAll(/\.linen-([\w-]+)/g)].map((m) => m[1]);
  assert.deepEqual([...new Set(linen)], ["plain"]);
});

test("cover art fades in from the top edge (mask: transparent 0 → .55 at 12% → solid at 26%)", () => {
  const css = read("css/shelf.css");
  const grad = "linear-gradient(to bottom, transparent 0, rgba(0, 0, 0, .55) 12%, #000 26%)";
  const rule = /\.cover-art \{\s*-webkit-mask-image: ([^;]+);\s*mask-image: ([^;]+);/.exec(css);
  assert.ok(rule, ".cover-art 缺 mask-image");
  assert.equal(rule[1], grad);
  assert.equal(rule[2], grad);
});
