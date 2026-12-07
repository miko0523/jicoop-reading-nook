// 前端打包：把 app/web/js/ 下的 ES 模块以 app.js 为入口合成一个 app.bundle.js、各张样式按 CSS_ORDER 合成一个 app.bundle.css。
// 为什么：启动要拿的文件越少，弱网下越不容易有一件卡住整页不开；合包后带版本号，反代可以给带 ?v= 的文件开长缓存。
//
// 用法（仓库根目录）：node tools/build_web.mjs [--out <目录>]
//   离线时可设 ESBUILD_BIN=<本机 esbuild 0.21.5 可执行文件> 直接调用，参数与 pnpm dlx 完全相同、产物逐字节一致。
//   不带 --out 写回 app/web/；测试用 --out 生成到临时目录再逐字节比对，保证提交的产物是最新的。
// 源码模块照旧留在 app/web/js/ 给测试用；index.html 只引用合包产物。
// esbuild 钉在 0.21.5，不压缩、不改名（产物可读、可逐字节复现）。
// 改了前端源码要换代际号 GENERATION（index.html 与各模块 import 里的 ?v= 同步替换），浏览器才会取新文件。
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const GENERATION = "v2";
export const ESBUILD = "esbuild@0.21.5";
// theme.css（四套主题 token）排最前；book.css（书详情）跟在 shelf.css 后；paper-loading.css（纸书加载态与首帧）跟在 paper.css 后
export const CSS_ORDER = ["theme.css", "base.css", "shelf.css", "book.css", "reader.css", "pages.css", "paper.css", "paper-loading.css"];

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const WEB = join(ROOT, "app", "web");
const BANNER = `// 生成文件，勿手改：node tools/build_web.mjs（${GENERATION}）`;

function outDir() {
  const i = process.argv.indexOf("--out");
  return i > 0 ? resolve(process.argv[i + 1]) : WEB;
}

export function buildCss() {
  const parts = CSS_ORDER.map((name) => `/* ---- ${name} ---- */\n${readFileSync(join(WEB, "css", name), "utf8")}`);
  return `/* 生成文件，勿手改：node tools/build_web.mjs（${GENERATION}） */\n${parts.join("\n")}`;
}

export function buildJs(outfile) {
  const args = [
    "dlx", ESBUILD, join(WEB, "js", "app.js"),
    "--bundle", "--format=esm", "--target=safari15", "--charset=utf8",
    "--legal-comments=none", `--banner:js=${BANNER}`, `--outfile=${outfile}`, "--log-level=warning",
  ];
  const bin = process.env.ESBUILD_BIN;
  const run = bin
    ? spawnSync(bin, args.slice(2), { cwd: ROOT, encoding: "utf8" })
    : spawnSync("pnpm", args, { cwd: ROOT, encoding: "utf8" });
  if (run.status !== 0) throw new Error(`esbuild 失败（${run.status}）：${run.stderr || run.stdout}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const out = outDir();
  mkdirSync(join(out, "js"), { recursive: true });
  mkdirSync(join(out, "css"), { recursive: true });
  buildJs(join(out, "js", "app.bundle.js"));
  writeFileSync(join(out, "css", "app.bundle.css"), buildCss());
  console.log(`built ${GENERATION} → ${out}`);
}
