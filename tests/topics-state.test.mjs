// 选题页的状态以后端按在任成员算出的 status 为准；历史认领（former）只读展示，不说「写作中」。
import assert from "node:assert/strict";
import test from "node:test";

globalThis.location = { pathname: "/v2/" };
const { topicState } = await import("../app/web/js/topics.js");

test("backend status wins; claims with only a removed member go back to open", () => {
  assert.equal(topicState({ status: "open", claims: { gone: { status: "writing", former: true } } }), "open");
  assert.equal(topicState({ status: "fulfilled", claims: { a: {}, gone: { former: true } } }), "fulfilled");
  assert.equal(topicState({ status: "active", claims: { a: {} } }), "active");
});

test("old backend without status falls back to claim count", () => {
  assert.equal(topicState({ claims: {} }), "open");
  assert.equal(topicState({ claims: { a: {} } }), "active");
  assert.equal(topicState({ status: "weird", claims: {} }), "open");
});
