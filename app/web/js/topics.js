// 选题信箱（添书页左栏「请他们写」）：走现有 GET/POST /api/topics。公网匿名模式下后端单独放行 POST /api/topics（app.py do_POST 顶部），
// 口令模式下靠登录会话；两种都不用前端另做判断，失败就把后端的话原样给主人看。
// 视觉第二版：从单独的 #/topics 页收进添书页（add.js），功能不变：投递、等待回应、已有回应（认领人 / 连载进度 / 更新节奏）。
import { api } from "./api.js?v=v2";
import { esc, toast, person } from "./people.js?v=v2";

const CAD = { daily: "日更", alternate: "隔日", free: "随缘" };

function claimLine(actor, c) {
  const who = person(actor).name; // 已移出成员表的认领者走中性回落，记录本身原样保留
  const published = Number(c.published_count) || 0;
  if (c.former) {
    // 历史认领：只读展示，不说「写作中」，也不算进选题状态
    const done = published ? `《${esc(c.title)}》 · 已上架 ${published} 章` : "未完成";
    return `<div class="t-claim former" style="opacity:.55"><b>${esc(who)}</b><span>历史认领 · ${done}</span></div>`;
  }
  const state = published
    ? (c.status === "completed" ? `《${esc(c.title)}》 · 已上架` : `《${esc(c.title)}》 · 连载中 · 已上架 ${published} 章`)
    : "写作中 · 内容仅作者可见";
  return `<div class="t-claim"><b>${esc(who)}</b><span>${state}${c.cadence ? " · " + (CAD[c.cadence] || esc(c.cadence)) : ""}</span></div>`;
}

/** 选题状态以后端按在任成员算出的 status 为准；老后端没有 status 时按有没有认领判断 */
export function topicState(t) {
  if (t && ["open", "active", "fulfilled"].includes(t.status)) return t.status;
  return Object.keys((t && t.claims) || {}).length ? "active" : "open";
}

const STATE_LABEL = { open: "待认领", active: "已有回应", fulfilled: "都写完了" };

function topicHtml(t) {
  const claims = Object.entries(t.claims || {});
  return `<article class="topic-item paper-grain">
    <div class="t-meta">${STATE_LABEL[topicState(t)]}${t.created_at ? "　·　" + esc(t.created_at) : ""}</div>
    <div class="t-prompt">${esc(String(t.prompt || ""))}</div>
    ${claims.map(([a, c]) => claimLine(a, c)).join("")}
  </article>`;
}

/** 卡片四段（标题 / 说明 / 输入 / 主按钮）+ 第五段历史；四段顺序与 upload.js 一致，添书页靠它左右对齐 */
export function topicsCardHtml() {
  return `<section class="add-card add-topics" id="add-topics" data-block="topics">
    <div class="add-head"><h2>请他们写</h2><span class="note">选题信箱</span></div>
    <p class="add-desc">丢下一颗种子：一个画面、一句台词或想看的设定，剩下的交给写故事的人。</p>
    <div class="add-input"><textarea class="topic-ta" id="prompt" maxlength="4000" placeholder="今天想看一个关于……的故事"></textarea></div>
    <div class="add-action"><button type="button" class="btn-primary" id="send">投进信箱</button></div>
    <div class="add-rest">
      <div class="topic-sub-bar"><span>等待回应</span><span id="waiting-n"></span></div>
      <div id="waiting" class="topic-list"></div>
      <details class="answered" id="answered" open hidden><summary class="topic-sub-bar"><span>已有回应</span><span id="answered-n"></span></summary><div id="claimed" class="topic-list"></div></details>
    </div>
  </section>`;
}

export async function mountTopics(card) {
  const $ = (sel) => card.querySelector(sel);
  const load = async () => {
    let list = [];
    try { list = await api.topics(); } catch (e) { $("#waiting").innerHTML = `<div class="none">信箱打不开（${esc(e.message)}）</div>`; return; }
    const waiting = list.filter((t) => topicState(t) === "open");
    const answered = list.filter((t) => topicState(t) !== "open");
    $("#waiting").innerHTML = waiting.length ? waiting.map(topicHtml).join("") : `<div class="none">暂时没有等待认领的种子。</div>`;
    $("#waiting-n").textContent = String(waiting.length);
    $("#claimed").innerHTML = answered.map(topicHtml).join("");
    $("#answered").hidden = !answered.length;
    $("#answered-n").textContent = String(answered.length);
  };
  const ta = $("#prompt"), btn = $("#send");
  btn.addEventListener("click", async () => {
    const prompt = ta.value.trim();
    if (!prompt) { ta.focus(); toast("先写点什么"); return; }
    btn.disabled = true;
    try {
      await api.createTopic(prompt);
      ta.value = ""; toast("已经投进信箱"); await load();
    } catch (e) {
      toast(e.status === 401 ? "现在不能投：需要主人身份，请先登录" : `没放进去（${e.message}）`);
    } finally { btn.disabled = false; }
  });
  await load();
}
