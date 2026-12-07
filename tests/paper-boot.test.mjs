// 纸书首帧：boot.js 在样式表生效前按本机设置挂 data-page-style / data-paper-theme / data-paper-boot，
// 首次打开或刷新直达阅读页时不先闪一帧默认样式；非阅读页、非纸书设置、读不到设置时一律不动。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../app/web/js/boot.js", import.meta.url), "utf8");

function runBoot({ hash = "", stored = null, throwOnRead = false } = {}) {
  const dataset = {};
  const context = vm.createContext({
    document: { documentElement: { dataset } },
    location: { href: "http://x/v2/", hash },
    localStorage: { getItem: () => { if (throwOnRead) throw new Error("隐私模式"); return stored; } },
    JSON,
  });
  vm.runInContext(source, context);
  return dataset;
}

test("paper setting on a reader URL marks the root before the stylesheet paints", () => {
  const ds = runBoot({ hash: "#/read/testbook/2", stored: JSON.stringify({ pageStyle: "paper", paperTheme: "night" }) });
  assert.deepEqual({ ...ds }, { pageStyle: "paper", paperTheme: "night", paperBoot: "1" });
});

test("paper setting off the reader keeps page style but no boot curtain; default setting touches nothing", () => {
  assert.deepEqual({ ...runBoot({ hash: "#/", stored: JSON.stringify({ pageStyle: "paper" }) }) }, { pageStyle: "paper", paperTheme: "day" });
  assert.deepEqual({ ...runBoot({ hash: "#/read/a/0", stored: JSON.stringify({ pageStyle: "default" }) }) }, {});
  assert.deepEqual({ ...runBoot({ hash: "#/read/a/0", stored: null }) }, {});
  assert.deepEqual({ ...runBoot({ hash: "#/read/a/0", stored: "{坏 json" }) }, {});
  assert.deepEqual({ ...runBoot({ hash: "#/read/a/0", throwOnRead: true }) }, {});
});

test("boot.js reads the same localStorage key as settings.js", () => {
  const settings = readFileSync(new URL("../app/web/js/settings.js", import.meta.url), "utf8");
  const key = /const KEY = "([^"]+)"/.exec(settings)[1];
  assert.ok(source.includes(`localStorage.getItem("${key}")`));
});

test("reader.js takes the boot curtain down and paints the paper loading page in paper settings", () => {
  const reader = readFileSync(new URL("../app/web/js/reader.js", import.meta.url), "utf8");
  assert.match(reader, /delete document\.documentElement\.dataset\.paperBoot/);
  assert.match(reader, /root\.innerHTML = paperLoadingHtml\(/);
  const css = readFileSync(new URL("../app/web/css/paper-loading.css", import.meta.url), "utf8");
  assert.match(css, /:root\[data-page-style="paper"\]\[data-paper-boot\] body \{/);
  assert.match(css, /\.paper-root \.paper-loading-hint \{/);
});
