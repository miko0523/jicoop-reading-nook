// 视觉第二版：封面探测结果记在本机（localStorage nook_v2_covers，一张表），再进书架直接按记录画对的版式。
// 覆盖：读写、按封面地址失效、坏数据当空表、配额异常不炸、网络错误不记成「没封面」且下次再探、表的上限。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../app/web/js/covers.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace(/^export /gm, "");
const KEY = "nook_v2_covers";
const flush = () => new Promise((resolve) => setImmediate(resolve));

/** images: url → "ok" | "error"；statuses: url → 状态码 | "neterr"（<img> 失败后补问状态码时用） */
function load({ stored = undefined, images = {}, statuses = {}, quota = false, base = "/v2" } = {}) {
  const store = new Map(stored === undefined ? [] : [[KEY, stored]]);
  const calls = { img: [], fetch: [] };
  const localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { if (quota) throw new Error("QuotaExceededError"); store.set(k, String(v)); },
  };
  class Image {
    set src(url) {
      calls.img.push(url);
      setImmediate(() => (images[url] === "ok" ? this.onload() : this.onerror()));
    }
  }
  const fetch = async (url) => {
    calls.fetch.push(url);
    const s = statuses[url];
    if (s === "neterr" || s === undefined) throw new TypeError("Failed to fetch");
    return { status: s };
  };
  const ctx = vm.createContext({ localStorage, Image, fetch, encodeURIComponent, JSON, Object, Math, Map, Promise,
    assetURL: (p) => `${base}/${p}` });
  vm.runInContext(source, ctx);
  return { ctx, store, calls, table: () => JSON.parse(store.get(KEY) || "{}") };
}

const A = "/v2/covers/a/cover.png", B = "/v2/covers/b/cover.png", C = "/v2/covers/c/cover.png";

test("probe results are written to the table and read back on the next page load", async () => {
  const first = load({ images: { [A]: "ok" }, statuses: { [B]: 404, [C]: 410 } });
  assert.deepEqual({ ...first.ctx.coverSync("a") }, { cover: null, known: false }); // 没记录：书架先画布面
  assert.deepEqual({ ...(await first.ctx.coverOf("a")) }, { cover: A, known: true });
  assert.deepEqual({ ...(await first.ctx.coverOf("b")) }, { cover: null, known: true });
  assert.deepEqual({ ...(await first.ctx.coverOf("c")) }, { cover: null, known: true });
  assert.deepEqual(first.table(), { [A]: 1, [B]: 0, [C]: 0 });
  // 下一次打开页面：没探测之前就按记录画
  const next = load({ stored: first.store.get(KEY) });
  assert.deepEqual({ ...next.ctx.coverSync("a") }, { cover: A, known: true });
  assert.deepEqual({ ...next.ctx.coverSync("b") }, { cover: null, known: true });
  assert.equal(next.ctx.coverProbed("a"), false); // 记录只管先画什么，本次仍会补探
  assert.equal(next.calls.img.length, 0);
});

test("a network error is not recorded as 'no cover', is not cached for the session, and is probed again", async () => {
  const s = load({ statuses: { [A]: "neterr", [B]: 500 } });
  assert.deepEqual({ ...(await s.ctx.coverOf("a")) }, { cover: null, known: false });
  assert.deepEqual({ ...(await s.ctx.coverOf("b")) }, { cover: null, known: false }); // 5xx 也说不准
  assert.equal(s.store.has(KEY), false);
  assert.equal(s.ctx.coverProbed("a"), false);
  await s.ctx.coverOf("a");
  assert.equal(s.calls.img.filter((u) => u === A).length, 2);
});

test("the table is keyed by the full cover address: a different address (new version / new mount) misses", async () => {
  const stored = JSON.stringify({ [A]: 0 });
  assert.deepEqual({ ...load({ stored }).ctx.coverSync("a") }, { cover: null, known: true });
  assert.deepEqual({ ...load({ stored, base: "/other-mount" }).ctx.coverSync("a") }, { cover: null, known: false });
  // 同一本书本次探到了图：记录从 0 改成 1，旧的「没图」失效
  const s = load({ stored, images: { [A]: "ok" } });
  await s.ctx.coverOf("a");
  assert.deepEqual(s.table(), { [A]: 1 });
});

test("broken or foreign data reads as an empty table and never throws", () => {
  for (const stored of ["{坏 json", "[1,0]", "42", "null", "\"x\"", JSON.stringify({ [A]: "yes", [B]: 2, [C]: 1 })]) {
    const s = load({ stored });
    assert.equal(s.ctx.coverRecord("a"), null, stored);
    assert.equal(s.ctx.coverRecord("b"), null, stored);
  }
  assert.equal(load({ stored: JSON.stringify({ [C]: 1 }) }).ctx.coverRecord("c"), 1);
});

test("a full or blocked localStorage does not break probing; the result still holds for this page", async () => {
  const s = load({ quota: true, images: { [A]: "ok" } });
  assert.deepEqual({ ...(await s.ctx.coverOf("a")) }, { cover: A, known: true });
  assert.deepEqual({ ...s.ctx.coverSync("a") }, { cover: A, known: true });
  const blocked = load();
  blocked.ctx.localStorage = null;
  vm.runInContext("localStorage = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); } };", blocked.ctx);
  assert.deepEqual({ ...blocked.ctx.coverSync("z") }, { cover: null, known: false });
});

test("the table keeps at most 400 entries, dropping the oldest", async () => {
  const many = Object.fromEntries(Array.from({ length: 400 }, (_, i) => [`/v2/covers/old${i}/cover.png`, 0]));
  const s = load({ stored: JSON.stringify(many), images: { [A]: "ok" } });
  await s.ctx.coverOf("a");
  const t = s.table();
  assert.equal(Object.keys(t).length, 400);
  assert.equal(t[A], 1);
  assert.equal("/v2/covers/old0/cover.png" in t, false);
  assert.equal(t["/v2/covers/old399/cover.png"], 0);
  await flush();
});
