// 划线（=重点）/ 写想法（=留言）的抽屉：带「通知谁」多选，默认值走 /api/annotations/<slug>/prefs
import { api } from "./api.js?v=v1";
import { NOTIFY_CHOICES, PEOPLE, esc, toast } from "./people.js?v=v1";
import { openSheet, closeSheet } from "./sheet.js?v=v1";

function chipHtml(key, on) {
  const p = PEOPLE[key];
  return `<button type="button" class="chip ${on ? "on" : ""}" data-actor="${esc(key)}"><i style="background:${p.color}"></i>${esc(p.name)}</button>`;
}

function labelFor(kind, chosen) {
  const verb = kind === "thought" ? "留下想法" : "划线";
  if (!chosen.length) return `${verb} · 只收藏`;
  if (NOTIFY_CHOICES.length > 1 && chosen.length === NOTIFY_CHOICES.length) return `${verb} · 通知全部成员`;
  return `${verb} · 通知${chosen.map((k) => PEOPLE[k].name).join("、")}`;
}

/**
 * @param {object} opts {slug, ch, anchor, p, o, kind: 'highlight'|'thought', book, onSaved}
 */
export async function openCompose(opts) {
  const { slug, ch, anchor, kind } = opts;
  const prefs = await api.prefs(slug);
  const chosen = new Set((prefs.default_notify || []).filter((k) => NOTIFY_CHOICES.includes(k)));
  const isAuthor = (k) => opts.book && opts.book.authorActor === k;
  const sourceHint = { last: "默认沿用了这本书上次的选择。", author: "默认勾了作者。", none: "导入的书默认不通知谁。" }[prefs.source] || "";
  const html = `
    <div class="compose">
      <button class="close" data-close aria-label="关闭">×</button>
      <div class="label">${kind === "thought" ? "写想法" : "划线"}</div>
      <div class="quote" style="margin-top:10px">${esc(anchor)}</div>
      ${kind === "thought" ? `<textarea class="input" id="note" placeholder="这里写你的想法"></textarea>` : `<div style="height:14px"></div>`}
      <div class="label" ${NOTIFY_CHOICES.length ? "" : "hidden"}>通知谁看　（可多选）</div>
      <div class="chips" id="chips" ${NOTIFY_CHOICES.length ? "" : "hidden"}>
        ${NOTIFY_CHOICES.map((k) => chipHtml(k, chosen.has(k))).join("")}
        ${NOTIFY_CHOICES.length > 1 ? `<button type="button" class="chip ${chosen.size === NOTIFY_CHOICES.length ? "on" : ""}" data-actor="family">全部</button>` : ""}
      </div>
      <div class="hint" id="hint"></div>
      <button class="btn" id="save"></button>
      <div class="only-hint" id="only" hidden>只收藏，不通知任何人</div>
    </div>`;
  const sheet = openSheet(html);
  const chips = sheet.querySelector("#chips");
  const btn = sheet.querySelector("#save");
  const hint = sheet.querySelector("#hint");
  const only = sheet.querySelector("#only");
  const note = sheet.querySelector("#note");
  const sync = () => {
    const list = NOTIFY_CHOICES.filter((k) => chosen.has(k));
    chips.querySelectorAll(".chip[data-actor]").forEach((c) => {
      const k = c.dataset.actor;
      c.classList.toggle("on", k === "family" ? list.length === NOTIFY_CHOICES.length : chosen.has(k));
      if (isAuthor(k) && !c.textContent.includes("作者")) c.insertAdjacentText("beforeend", " · 作者");
    });
    btn.textContent = labelFor(kind, list);
    only.hidden = list.length > 0;
    hint.textContent = list.length ? `${sourceHint}同一本书下次会沿用这次的选择。` : `${sourceHint}都不勾 = 只收藏，不通知任何人。`;
  };
  chips.addEventListener("click", (e) => {
    const c = e.target.closest(".chip[data-actor]");
    if (!c) return;
    const k = c.dataset.actor;
    if (k === "family") {
      if (chosen.size === NOTIFY_CHOICES.length) chosen.clear(); else NOTIFY_CHOICES.forEach((x) => chosen.add(x));
    } else if (chosen.has(k)) chosen.delete(k); else chosen.add(k);
    sync();
  });
  sync();
  if (note) setTimeout(() => note.focus(), 80);
  btn.addEventListener("click", async () => {
    const text = note ? note.value.trim() : "";
    if (kind === "thought" && !text) { note.focus(); toast("想法还空着"); return; }
    const list = NOTIFY_CHOICES.filter((k) => chosen.has(k));
    const payload = { anchor, note: text, who: "user", notify: list.length && list.length === NOTIFY_CHOICES.length ? ["family"] : list };
    if (Number.isInteger(opts.p) && Number.isInteger(opts.o)) { payload.p = opts.p; payload.o = opts.o; }
    btn.disabled = true;
    try {
      await api.addAnnotation(slug, ch, payload);
      closeSheet();
      toast(list.length ? `已${kind === "thought" ? "留下想法" : "划线"}，通知了${NOTIFY_CHOICES.length > 1 && list.length === NOTIFY_CHOICES.length ? "全部成员" : list.map((k) => PEOPLE[k].name).join("、")}` : "只收藏了，没通知任何人");
      if (opts.onSaved) opts.onSaved();
    } catch (e) {
      btn.disabled = false;
      toast(e.status === 400 ? "没存上：通知对象不对" : `没存上（${e.message}）`);
    }
  });
}
