// 合包守门：index.html 只引两件带代际号的产物（一张样式、一个模块）；提交的产物和现在的源码逐字节一致。
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { CSS_ORDER, GENERATION, buildCss } from "../tools/build_web.mjs";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const WEB = join(ROOT, "app", "web");
const read = (...p) => readFileSync(join(WEB, ...p), "utf8");

test("index.html loads one stylesheet and one module, both on the current generation", () => {
  const html = read("index.html");
  const scripts = [...html.matchAll(/<script\b[^>]*\bsrc="([^"]+)"[^>]*>/g)].map((m) => m[0]);
  const sheets = [...html.matchAll(/<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(scripts, [
    `<script type="module" src="js/app.bundle.js?v=${GENERATION}">`,
  ]);
  assert.deepEqual(sheets, [`css/app.bundle.css?v=${GENERATION}`]);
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

test("no startup beacon code ships in the page or the bundle", () => {
  assert.doesNotMatch(read("index.html"), /boot\.js/);
  assert.doesNotMatch(read("js", "app.bundle.js"), /__nookBoot|__boot\?/);
});
