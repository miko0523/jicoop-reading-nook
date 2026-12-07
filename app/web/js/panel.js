// 划线 / 想法面板：两个 tab；有新的 tab 亮红点；未读排最前、点一条跳到对应章节；
// 未读区和当前章节隔开；没有未读只展示当前章节的。展示即已读（口径见 unread.js）。
import { bookEntries, bookUnread, annoKind, reloadChapterAnnos } from "./store.js?v=v2";
import { markSeen, state as unreadState } from "./unread.js?v=v2";
import { avatar, person, esc, chapterLabel, toast, canManageAnnotation } from "./people.js?v=v2";
import { api } from "./api.js?v=v2";

const TAB_NAME = { highlight: "划线", thought: "想法" };

function ownerActions(anno) {
  if (!canManageAnnotation(anno)) return "";
  return `<div class="owner-actions"><button type="button" data-anno-action="edit">编辑</button>
    <button type="button" data-anno-action="delete">删除</button></div>`;
}

// 章节改过、划的那句已经不在新正文里了，批注照样留着，引文旁标一下
const gone = (anno) => (anno.anchor_gone ? `<span class="gone">原句已改</span>` : "");

function itemHtml(entry, isUnread, curCh) {
  const { anno, ch } = entry;
  const kind = annoKind(anno);
  const replies = (anno.replies || []).filter((r) => r.actor);
  const jump = ch !== curCh || isUnread
    ? `<div class="jump">${esc(chapterLabel(ch))}${Number.isInteger(anno.p) ? ` · 第 ${anno.p + 1} 段` : ""} →</div>` : "";
  if (isUnread) {
    const r = entry.reply;
    return `<div class="item" data-id="${esc(anno.id)}" data-ch="${ch}">
      <div class="who">${avatar(r.actor)}${esc(person(r.actor).name)} 回复了你<span class="new">新</span></div>
      <div class="q">${esc(anno.anchor)}${gone(anno)}</div>
      ${anno.note ? `<div class="t" style="color:var(--mute)">${esc(anno.note)}</div>` : ""}
      <div class="re"><div class="t">${esc(r.text)}</div></div>${ownerActions(anno)}${jump}</div>`;
  }
  const to = Array.isArray(anno.notify)
    ? (anno.notify.length ? `　→ ${anno.notify.map((k) => person(k).name).join("、")}` : "　→ 只收藏")
    : "";
  return `<div class="item" data-id="${esc(anno.id)}" data-ch="${ch}">
    <div class="who">${avatar("user")}${esc(person("user").name)} 的${TAB_NAME[kind]}${esc(to)}</div>
    <div class="q" style="border-color:var(--owner)">${esc(anno.anchor)}${gone(anno)}</div>
    ${anno.note ? `<div class="t">${esc(anno.note)}</div>` : ""}
    ${replies.map((r) => `<div class="re"><div class="who">${avatar(r.actor)}${esc(person(r.actor).name)} 回复</div><div class="t">${esc(r.text)}</div></div>`).join("")}
    ${ownerActions(anno)}${jump}</div>`;
}

/** 面板正文（不含 tab 行）。返回 html + 展示出来的未读 key（调用方决定何时 markSeen） */
export function panelBody(slug, kind, curCh) {
  const unread = bookUnread(slug, kind);
  const cur = bookEntries(slug, kind).filter((e) => e.ch === curCh).reverse();
  let html = "";
  if (unread.length) {
    html += `<div class="panel-sec"><span>给你的 · 未读 ${unread.length}</span><span>点一条跳到原文</span></div>`;
    html += unread.map((u) => itemHtml(u, true, curCh)).join("");
    html += `<div class="sep"></div>`;
  }
  html += `<div class="panel-sec"><span>本章 · ${esc(chapterLabel(curCh))}</span><span>${cur.length}</span></div>`;
  html += cur.length
    ? `<div class="cur-chap">${cur.map((e) => itemHtml(e, false, curCh)).join("")}</div>`
    : `<div class="none">这一章还没有${TAB_NAME[kind]}。选中一段文字就能${kind === "thought" ? "写想法" : "划线"}。</div>`;
  return { html, unread };
}

export function tabsHtml(slug, active, curCh) {
  return `<div class="ptabs">${["highlight", "thought"].map((k) => {
    const n = bookEntries(slug, k).filter((e) => e.ch === curCh).length;
    const has = bookUnread(slug, k).length > 0;
    return `<button type="button" data-tab="${k}" class="${k === active ? "on" : ""} ${has ? "has" : ""}">${TAB_NAME[k]} ${n}</button>`;
  }).join("")}</div>`;
}

/**
 * 把面板挂进容器。onJump(ch, id) 由阅读页处理跳章/滚到划线处。
 */
export function mountPanel(container, { slug, curCh, tab, onJump, onSeen, onMutated }) {
  let active = tab || "thought";
  const render = async () => {
    const { html, unread } = panelBody(slug, active, curCh);
    container.innerHTML = tabsHtml(slug, active, curCh) + `<div class="hr" style="margin-top:0"></div><div class="panel">${html}</div>`;
    if (!unread.length) return;
    // 展示出来即已读：POST /api/reader/seen；同步失败不吞——面板上写一行，红点/书签照旧留着
    const ok = await markSeen(slug, unread);
    if (!ok) container.querySelector(".panel").insertAdjacentHTML("afterbegin", `<div class="sync-note">${unreadState.lastError || "已读没同步到服务器"}</div>`);
    if (onSeen) onSeen();
  };
  container.addEventListener("click", (e) => {
    const t = e.target.closest("[data-tab]");
    if (t) { active = t.dataset.tab; render(); return; }
    const it = e.target.closest(".item[data-id]");
    const action = e.target.closest("[data-anno-action]");
    if (action && it) {
      e.stopPropagation();
      const anno = bookEntries(slug, active).find((entry) => entry.anno.id === it.dataset.id)?.anno;
      if (!canManageAnnotation(anno)) return;
      if (action.dataset.annoAction === "edit") {
        const note = window.prompt("编辑这条批注", anno.note || "");
        if (note === null) return;
        api.updateAnnotation(slug, Number(it.dataset.ch), anno.id, note)
          .then(() => reloadChapterAnnos(slug, Number(it.dataset.ch)))
          .then(() => { render(); if (onMutated) onMutated(); })
          .catch((err) => toast(`没改上（${err.message}）`));
      } else if (window.confirm("删除这条批注？")) {
        api.deleteAnnotation(slug, Number(it.dataset.ch), anno.id)
          .then(() => reloadChapterAnnos(slug, Number(it.dataset.ch)))
          .then(() => { render(); if (onMutated) onMutated(); })
          .catch((err) => toast(`没删掉（${err.message}）`));
      }
      return;
    }
    if (it && onJump) onJump(Number(it.dataset.ch), it.dataset.id);
  });
  render();
  return { render, setTab: (k) => { active = k; render(); } };
}
