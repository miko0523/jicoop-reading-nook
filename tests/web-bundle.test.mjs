// 合包守门：index.html 只引两件带代际号的产物（一张样式、一个模块）；提交的产物和现在的源码逐字节一致。
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { CSS_ORDER, GENERATION, buildCss } from "../tools/build_web.mjs";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const WEB = join(ROOT, "app", "web");
const read = (...p) => readFileSync(join(WEB, ...p), "utf8");

test("index.html loads boot.js first, then one stylesheet and one module, all on the current generation", () => {
  const html = read("index.html");
  const scripts = [...html.matchAll(/<script\b[^>]*\bsrc="([^"]+)"[^>]*>/g)].map((m) => m[0]);
  const sheets = [...html.matchAll(/<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(scripts, [
    `<script src="js/boot.js?v=${GENERATION}">`,
    `<script type="module" src="js/app.bundle.js?v=${GENERATION}">`,
  ]);
  assert.deepEqual(sheets, [`css/app.bundle.css?v=${GENERATION}`]);
  assert.ok(html.indexOf("js/boot.js") < html.indexOf("css/app.bundle.css"), "boot.js 必须排在样式表前面，首帧才不白闪");
  assert.notEqual(GENERATION, "v1", "视觉第二版换了页面结构和合包样式，代际必须进到 v2");
});

test("committed bundles are byte-identical to a fresh build", () => {
  const out = mkdtempSync(join(tmpdir(), "nook-bundle-"));
  const run = spawnSync(process.execPath, [join(ROOT, "tools", "build_web.mjs"), "--out", out], { encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr || run.stdout);
  assert.equal(readFileSync(join(out, "js", "app.bundle.js"), "utf8"), read("js", "app.bundle.js"), "app.bundle.js 过期：重跑 node tools/build_web.mjs");
  assert.equal(readFileSync(join(out, "css", "app.bundle.css"), "utf8"), read("css", "app.bundle.css"), "app.bundle.css 过期：重跑 node tools/build_web.mjs");
});

test("css bundle keeps every rule of the four sheets in order", () => {
  const css = buildCss();
  let at = 0;
  for (const name of CSS_ORDER) {
    const at2 = css.indexOf(read("css", name), at);
    assert.ok(at2 >= at, `${name} 不在合包里或顺序不对`);
    at = at2;
  }
  assert.doesNotMatch(css, /@font-face|fonts\//, "不打包网页字体，只走系统字体栈");
});

test("visual v2: theme tokens load first, the new modules are bundled, the retired spine code is gone", () => {
  assert.equal(CSS_ORDER[0], "theme.css", "四套主题 token 必须排在所有样式前面");
  assert.ok(CSS_ORDER.indexOf("book.css") > CSS_ORDER.indexOf("shelf.css"));
  assert.ok(CSS_ORDER.indexOf("book.css") < CSS_ORDER.indexOf("reader.css"), "书详情外观要在目录基础样式之前、阅读页之前");
  assert.ok(CSS_ORDER.indexOf("paper-loading.css") > CSS_ORDER.indexOf("paper.css"));
  const bundle = read("js", "app.bundle.js");
  for (const marker of ["function renderAdd(", "function routeOf(", "function mountTopics(", "function mountUpload(", "function themeOf(", "function createNeighborStore(", "function ownerTokens("]) {
    assert.ok(bundle.includes(marker), `合包里少了 ${marker}`);
  }
  assert.ok(!readdirSync(join(WEB, "js")).includes("spinecolor.js"), "书脊取色模块已随书脊一起下线");
  assert.ok(!bundle.includes("dominantColor") && !bundle.includes("fitCoverArt"), "旧书脊代码不该还在合包里");
  const css = read("css", "app.bundle.css");
  assert.doesNotMatch(css, /\.spine[\s.{:,]/, "旧书脊样式不该还在合包里（纸书的 .spine-gutter 不算）");
});

test("no startup beacon code ships in the page, boot.js or the bundle", () => {
  // boot.js 只按本机设置挂首帧的 data-* 属性，不打点、不发请求
  const boot = read("js", "boot.js");
  assert.doesNotMatch(boot, /__nookBoot|__boot|new Image|fetch\(|XMLHttpRequest|sendBeacon/);
  assert.doesNotMatch(read("index.html"), /__boot/);
  assert.doesNotMatch(read("js", "app.bundle.js"), /__nookBoot|__boot\?/);
});
