// 成员表驱动的人名/人色/通知对象（people.js）：代码里不写死成员，全部来自 /api/members 的数据。
import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_SITE_NAME, FORMER_MEMBER, NOTIFY_CHOICES, PEOPLE, SITE, applyMembers, safeLinkURL, authorActor, canManageAnnotation, legendHtml, legendKeys, person,
} from "../app/web/js/people.js";

const SAMPLE = {
  owner: { name: "读者甲", short: "读", color: "#aa5500" },
  agents: [
    { id: "robin", name: "知更", short: "知", color: "#123456" },
    { id: "wren-2", name: "<鹪鹩>", short: "鹪", color: "#aabbcc" },
  ],
};

test("before members load only the owner exists; no member is hard-coded", () => {
  assert.deepEqual(Object.keys(PEOPLE), ["user"]);
  assert.deepEqual(NOTIFY_CHOICES, []);
  assert.equal(authorActor("知更"), null);
});

test("applyMembers fills people, notify choices, legend and author lookup in config order", () => {
  applyMembers(SAMPLE);
  assert.deepEqual(Object.keys(PEOPLE), ["robin", "wren-2", "user"]);
  assert.deepEqual(NOTIFY_CHOICES, ["robin", "wren-2"]);
  assert.deepEqual(legendKeys(), ["user", "robin", "wren-2"]);
  assert.deepEqual(person("user"), { name: "读者甲", short: "读", color: "#aa5500" });
  assert.equal(authorActor("知更"), "robin");
  assert.equal(authorActor("constructor"), null, "作者反查不能撞上 Object 原型");
  assert.equal(person("constructor").name, FORMER_MEMBER, "不在成员表里的 id 走中性回落");
  assert.match(legendHtml(), /&lt;鹪鹩&gt;/, "图例里的成员名要转义");
  assert.doesNotMatch(legendHtml(), /<鹪鹩>/);
});

test("bad entries are dropped or neutralised instead of reaching HTML", () => {
  applyMembers({
    owner: { name: "我", color: "red;background:url(x)" },
    agents: [
      { id: "Bad Id", name: "x", color: "#111111" },
      { id: "user", name: "冒充主人", color: "#111111" },
      { id: "ok", name: "好", color: "javascript:alert(1)" },
      { id: "ok", name: "重复", color: "#222222" },
    ],
  });
  assert.deepEqual(NOTIFY_CHOICES, ["ok"]);
  assert.equal(person("ok").name, "好");
  assert.equal(person("ok").color, "rgba(28,28,28,.4)");
  assert.equal(person("user").color, "rgba(28,28,28,.4)");
  assert.equal(person("user").name, "我");
});

test("a failed or empty members payload leaves only the owner", () => {
  applyMembers(null);
  assert.deepEqual(Object.keys(PEOPLE), ["user"]);
  assert.deepEqual(NOTIFY_CHOICES, []);
  assert.deepEqual(legendKeys(), ["user"]);
});

test("owner identity and manage rights come from the backend payload, not literals", () => {
  const anno = (owner) => ({ id: "a1", owner });
  applyMembers({ ...SAMPLE, owner: { ...SAMPLE.owner, id: "me", ids: ["me", "old-me"] } });
  assert.equal(canManageAnnotation(anno("me")), false, "没有 viewer.can_manage 时不给编辑/删除");
  applyMembers({ ...SAMPLE, owner: { ...SAMPLE.owner, id: "me", ids: ["me", "old-me"] }, viewer: { can_manage: true } });
  assert.equal(canManageAnnotation(anno("me")), true);
  assert.equal(canManageAnnotation(anno("old-me")), true, "历史主人 id 也算主人");
  assert.equal(canManageAnnotation(anno("robin")), false);
  assert.equal(canManageAnnotation(anno(undefined)), false, "没有 owner 字段的老批注不给按钮");
  assert.equal(canManageAnnotation({ owner: "owner" }), false, "前端不认任何写死的 id");
  applyMembers(null);
  assert.equal(canManageAnnotation(anno("me")), false);
});

test("author lookup prefers author_id; a removed member's id never falls back to a name", () => {
  applyMembers(SAMPLE);
  assert.equal(authorActor({ author: "旧名字", author_id: "robin" }), "robin", "改名后仍按 id 归属");
  assert.equal(authorActor({ author: "知更", author_id: "gone-member" }), null, "已移出的成员不按名字猜到别人头上");
  assert.equal(authorActor({ author: "知更" }), "robin", "没有 id 的旧书按名字反查");
  assert.equal(authorActor({ author: "user", author_id: "user" }), null);
  assert.equal(authorActor("知更"), "robin", "兼容旧调用");
});

test("site name and optional home link come from /api/members; unsafe links are dropped", () => {
  applyMembers(SAMPLE);
  assert.deepEqual(SITE, { name: DEFAULT_SITE_NAME, homeLink: null, flipSoundURL: "" }, "不配就没有返回链接");
  applyMembers({ ...SAMPLE, site: { name: "小书房", home_link: { label: "回首页", url: "https://example.com/" } } });
  assert.deepEqual(SITE, { name: "小书房", homeLink: { label: "回首页", url: "https://example.com/" }, flipSoundURL: "" });
  applyMembers({ ...SAMPLE, site: { name: "小书房", home_link: { label: "回首页", url: "/portal/" } } });
  assert.equal(SITE.homeLink.url, "/portal/");
  for (const url of ["javascript:alert(1)", "//evil.example.com/", "data:text/html,x", "https://a b", "/a\\b", "ftp://x/", "", null, 3, "rel/path"]) {
    assert.equal(safeLinkURL(url), null, String(url));
    applyMembers({ ...SAMPLE, site: { name: "x", home_link: { label: "回首页", url } } });
    assert.equal(SITE.homeLink, null, String(url));
  }
  applyMembers({ ...SAMPLE, site: { name: "", home_link: { label: "", url: "/" } } });
  assert.deepEqual(SITE, { name: DEFAULT_SITE_NAME, homeLink: null, flipSoundURL: "" });
  applyMembers(null);
  assert.deepEqual(SITE, { name: DEFAULT_SITE_NAME, homeLink: null, flipSoundURL: "" });
});

test("custom flip sound only accepts same-site paths", () => {
  applyMembers({ ...SAMPLE, site: { name: "x", flip_sound_url: "/v2/assets/my-flip.mp3" } });
  assert.equal(SITE.flipSoundURL, "/v2/assets/my-flip.mp3");
  for (const url of ["https://example.com/f.mp3", "//example.com/f.mp3", "javascript:x", "f.mp3", null]) {
    applyMembers({ ...SAMPLE, site: { name: "x", flip_sound_url: url } });
    assert.equal(SITE.flipSoundURL, "", String(url));
  }
});
