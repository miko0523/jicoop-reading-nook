// 视觉第二版：四套主题里承载信息的小字（说明 mute、辅助 aux：日期、计数、章数、时间、状态、图例）
// 在页面底 / 卡片底 / 纸面上都 ≥ 4.5:1；输入框占位提示 ≥ 3:1；层次保持 正文 > 说明 > 辅助 > 占位。
// 这里守住 theme.css 的基础变量；封面、布面、信息卡（带图和滤镜的底）没有在这里算。
// 主人色是配置项：新章胶囊等主人色小字的字色由 people.js ownerTokens() 按配置算，这里对几种颜色核对 ≥ 4.5:1。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { OWNER_INK_GROUNDS, contrastRatio, ownerTokens } from "../app/web/js/people.js";

const css = readFileSync(new URL("../app/web/css/theme.css", import.meta.url), "utf8");
const block = (sel) => {
  const i = css.indexOf(sel);
  const body = css.slice(css.indexOf("{", i) + 1, css.indexOf("}", i));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
};
const base = block(':root,\n:root[data-theme="default-day"]');
const THEMES = {
  "default-day": base,
  "default-night": { ...base, ...block(':root[data-theme="default-night"]') },
  "paper-day": { ...base, ...block(':root[data-theme="paper-day"]') },
  "paper-night": { ...base, ...block(':root[data-theme="paper-night"]') },
};
const parse = (c) => c.startsWith("#")
  ? [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)).concat(1)
  : (([r, g, b, a = 1]) => [r, g, b, a])(c.match(/[\d.]+/g).map(Number));
const over = (f, b) => [0, 1, 2].map((i) => f[i] * f[3] + b[i] * (1 - f[3])).concat(1);
const lum = (c) => c.slice(0, 3).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; })
  .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
const ratio = (fg, bg) => { const [a, b] = [lum(over(fg, bg)), lum(bg)].sort((x, y) => y - x); return (a + 0.05) / (b + 0.05); };

for (const [name, t] of Object.entries(THEMES)) {
  test(`${name}: info text ≥ 4.5 on room / card / paper, placeholder ≥ 3, hierarchy kept`, () => {
    for (const ground of ["bg", "surface", "surface-paper"]) {
      const bg = parse(t[ground]);
      const r = Object.fromEntries(["ink", "mute", "aux", "placeholder"].map((k) => [k, ratio(parse(t[k]), bg)]));
      assert.ok(r.mute >= 4.5, `${name} mute / ${ground} = ${r.mute.toFixed(2)}`);
      assert.ok(r.aux >= 4.5, `${name} aux / ${ground} = ${r.aux.toFixed(2)}`);
      assert.ok(r.placeholder >= 3, `${name} placeholder / ${ground} = ${r.placeholder.toFixed(2)}`);
      assert.ok(r.ink > r.mute && r.mute > r.aux && r.aux > r.placeholder, `${name} 层次 ${JSON.stringify(r)}`);
      assert.ok(r.mute - r.aux >= 1, `${name} 说明和辅助要分得开（${ground}）：${r.mute.toFixed(2)} / ${r.aux.toFixed(2)}`);
    }
  });
}

const solid = (c) => "#" + over(parse(c), [255, 255, 255, 1]).slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
const grounds = (names) => names.flatMap((n) => ["bg", "surface", "surface-paper"].map((g) => THEMES[n][g]));
const LIGHT = grounds(["default-day", "paper-day"]);
const DARK = grounds(["default-night", "paper-night"]);

test("owner-ink grounds in people.js are the worst-case grounds of theme.css", () => {
  const lum1 = (c) => lum(parse(c));
  const darkestLight = LIGHT.reduce((a, b) => (lum1(b) < lum1(a) ? b : a));
  const lightestDark = DARK.reduce((a, b) => (lum1(b) > lum1(a) ? b : a));
  assert.equal(OWNER_INK_GROUNDS.light.toUpperCase(), darkestLight.toUpperCase());
  assert.equal(OWNER_INK_GROUNDS.dark.toUpperCase(), lightestDark.toUpperCase());
});

for (const color of ["#F4813B", "#D8BC6E", "#1B3A6B", "#2F5D50", "#FFFFFF", "#000000", "#7F7F7F"]) {
  test(`owner colour ${color}: its small-text ink is ≥ 4.5 on every light and dark ground`, () => {
    const t = ownerTokens(color);
    assert.equal(t["--owner"], color);
    for (const g of LIGHT) assert.ok(contrastRatio(t["--owner-ink-light"], solid(g)) >= 4.5, `${color} light / ${g}`);
    for (const g of DARK) assert.ok(contrastRatio(t["--owner-ink-dark"], solid(g)) >= 4.5, `${color} dark / ${g}`);
  });
}

test("theme.css reads the computed owner ink, with a sane fallback before members load", () => {
  assert.match(css, /--owner-ink: var\(--owner-ink-light, #B84C0A\);/);
  assert.match(css, /:root\[data-theme="default-night"\] \{[^}]*--owner-ink: var\(--owner-ink-dark, var\(--owner\)\);/);
  assert.doesNotMatch(css, /--qi\b|--qi-/);
});
