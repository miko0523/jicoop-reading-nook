// 选题信箱（发选题）：走现有 GET/POST /api/topics。公网匿名模式下后端单独放行 POST /api/topics（app.py do_POST 顶部），
// 口令模式下靠登录会话；两种都不用前端另做判断，失败就把后端的话原样给主人看。
import { api } from "./api.js?v=v1";
import { esc, toast, person } from "./people.js?v=v1";

const CAD = { daily: "日更", alternate: "隔日", free: "随缘" };

function claimLine(actor, c) {
  const who = person(actor).name; // 已移出成员表的认领者走中性回落，记录本身原样保留
  const published = Number(c.published_count) || 0;
  if (c.former) {
    // 历史认领：只读展示，不说「写作中」，也不算进选题状态
    const done = published ? `《${esc(c.title)}》 · 已上架 ${published} 章` : "未完成";
    return `<div class="claim former" style="opacity:.55"><b>${esc(who)}</b><span>历史认领 · ${done}</span></div>`;
  }
  const state = published
    ? (c.status === "completed" ? `《${esc(c.title)}》 · 已上架` : `《${esc(c.title)}》 · 连载中 · 已上架 ${published} 章`)
    : "写作中 · 内容仅作者可见";
  return `<div class="claim"><b>${esc(who)}</b><span>${state}${c.cadence ? " · " + (CAD[c.cadence] || esc(c.cadence)) : ""}</span></div>`;
}

/** 选题状态以后端按在任成员算出的 status 为准；老后端没有 status 时按有没有认领判断 */
export function topicState(t) {
  if (t && ["open", "active", "fulfilled"].includes(t.status)) return t.status;
  return Object.keys((t && t.claims) || {}).length ? "active" : "open";
}

const STATE_LABEL = { open: "待认领", active: "已有回应", fulfilled: "都写完了" };

function topicHtml(t) {
  const claims = Object.entries(t.claims || {});
  const prompt = String(t.prompt || "");
  return `<article class="topic">
    <div class="label">${STATE_LABEL[topicState(t)]}${t.created_at ? "　·　" + esc(t.created_at) : ""}</div>
    <div class="prompt serif">${esc(prompt)}</div>
    ${claims.map(([a, c]) => claimLine(a, c)).join("")}
  </article>`;
}

export async function renderTopics(root) {
  root.innerHTML = `
    <div class="page">
      <a class="back" href="#/">← 书架</a>
      <div class="page-head"><div><div class="label">选题信箱</div><h1>发选题</h1>
        <div class="sub">丢下一颗种子，剩下的交给写故事的人。</div></div></div>
      <section class="compose-topic">
        <textarea class="input" id="prompt" maxlength="4000" placeholder="今天想看一个关于……的故事"></textarea>
        <button class="btn" id="send">投进信箱</button>
      </section>
      <div class="label" style="margin-top:28px">等待回应</div>
      <div id="waiting" class="topic-list"></div>
      <details class="answered" id="answered" hidden><summary class="label" id="answered-sum">已有回应</summary><div id="claimed" class="topic-list"></div></details>
    </div>`;
  const load = async () => {
    let list = [];
    try { list = await api.topics(); } catch (e) { root.querySelector("#waiting").innerHTML = `<div class="none">信箱打不开（${esc(e.message)}）</div>`; return; }
    const waiting = list.filter((t) => topicState(t) === "open");
    const answered = list.filter((t) => topicState(t) !== "open");
    root.querySelector("#waiting").innerHTML = waiting.length ? waiting.map(topicHtml).join("") : `<div class="none">暂时没有等待认领的种子。</div>`;
    root.querySelector("#claimed").innerHTML = answered.map(topicHtml).join("");
    root.querySelector("#answered").hidden = !answered.length;
    root.querySelector("#answered-sum").textContent = `已有回应（${answered.length}）`;
  };
  const ta = root.querySelector("#prompt"), btn = root.querySelector("#send");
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
