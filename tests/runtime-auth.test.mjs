// 前端 CSRF 头：只在后端 /api/members 的 auth 段下发了 cookie/头名时才带，名字不合法就不带；不写死任何网关名。
import assert from "node:assert/strict";
import test from "node:test";

globalThis.location = { pathname: "/v2/" };
globalThis.document = { cookie: "gw_csrf=tok%201; other=x" };
const calls = [];
globalThis.fetch = (url, opts) => { calls.push({ url, opts }); return Promise.resolve({ ok: true }); };
const { apiFetch, configureAuth } = await import("../app/web/js/runtime.js");

test("no CSRF header by default (passcode mode)", async () => {
  calls.length = 0;
  await apiFetch("topics", { method: "POST", body: "{}" });
  assert.deepEqual([...calls[0].opts.headers.keys()], []);
});

test("configured cookie/header names are used for writes only", async () => {
  configureAuth({ mode: "proxy_assertion", csrf_cookie: "gw_csrf", csrf_header: "X-Gw-CSRF" });
  calls.length = 0;
  await apiFetch("topics", { method: "POST", body: "{}" });
  await apiFetch("books");
  assert.equal(calls[0].opts.headers.get("X-Gw-CSRF"), "tok 1");
  assert.equal(calls[1].opts.headers.get("X-Gw-CSRF"), null);
});

test("malformed names are ignored", async () => {
  configureAuth({ csrf_cookie: "gw_csrf;evil", csrf_header: "X-Gw-CSRF" });
  calls.length = 0;
  await apiFetch("topics", { method: "POST" });
  assert.deepEqual([...calls[0].opts.headers.keys()], []);
  configureAuth(undefined);
});
