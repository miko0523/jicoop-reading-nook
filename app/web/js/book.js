// 书详情页：头图占位（封面管线以后接）+ 章节目录 + 继续读
import { api } from "./api.js?v=v1";
import { chapterDateLabel, findBook, loadBookAnnotations, serialTag, progressOf, resumeOf, counts, bookUnread, bookStatus } from "./store.js?v=v1";
import { esc, chapterLabel } from "./people.js?v=v1";
import { markChaptersSeen } from "./unread.js?v=v1";
import { coverOf, coverSync } from "./covers.js?v=v1";

function dayTag(book, i) {
  const day = chapterDateLabel(book, i);
  return day ? `<span class="d">${esc(day)}</span>` : "";
}

function unreadByChapter(slug) {
  const map = {};
  for (const u of bookUnread(slug)) map[u.ch] = (map[u.ch] || 0) + 1;
  return map;
}

export async function renderBook(root, slug, isCurrent = () => true) {
  root.innerHTML = `<div class="loading label">翻开中…</div>`;
  const book = await findBook(slug);
  if (!isCurrent()) return;
  if (!book) { root.innerHTML = `<div class="err">没找到这本书。<a href="#/">← 回书架</a></div>`; return; }
  markChaptersSeen(slug, book.chapters.length); // 打开书 = 新章小圆点看过了
  const art = coverSync(slug);
  if (book.chapters.length) api.chapter(slug, 0).then((first) => {
    if (!isCurrent()) return;
    // 取第一段"像正文的"：跳过「主人：」这类称呼行、分隔符和太短的行（否则会把开头的称呼行当成摘要）
    const lines = String(first.text || "").split("\n").map((s) => s.trim()).filter(Boolean);
    const line = lines.find((s) => s.length >= 8 && !/[：:]$/.test(s)) || lines[0] || "";
    const tagline = root.querySelector(".tagline");
    tagline.textContent = line.length > 48 ? line.slice(0, 48) + "…" : line;
    tagline.hidden = !line;
  }).catch(() => {});
  const prog = progressOf(book);
  const tag = serialTag(book);
  const status = bookStatus(book);
  const who = book.author ? `${esc(book.author)} 著` : "导入的书";
  const statusText = tag ? (tag === "连载" ? "连载中" : "已完结") : (status === "finished" ? "读完了" : `${book.chapters.length} 章`);
  const updated = book.updated || book.created || "";
  const opened = new Set(prog.seen); // 打开过的章：「读过」只认它，跳章读不会把中间没开过的章也标成读过
  const toc = (byCh) => book.chapters.map((title, i) => {
    const right = byCh[i] ? `<span class="pill owner">${byCh[i]} 条给你</span>`
      : (prog.started && i !== prog.ch && opened.has(i) ? `<span class="r">读过</span>` : (prog.started && i === prog.ch ? `<span class="r">读到这里</span>` : ""));
    return `<li class="${prog.started && i === prog.ch ? "cur" : ""}" data-ch="${i}"><span><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(title)}${dayTag(book, i)}</span>${right}</li>`;
  }).join("");
  const resume = resumeOf(book);
  const nextCh = resume !== null ? resume : (prog.started ? prog.ch : 0);
  root.innerHTML = `
    <div class="book-page">
      <a class="back" href="#/">← 书架</a>
      <div class="hero${art.cover ? " has-img" : ""}"><div class="bgart"${art.cover ? ` style="background-image:url('${art.cover}')"` : ""}></div>
        <div class="label">${who}　·　${statusText}</div>
        <div><h1>${esc(book.title)}</h1><div class="tagline" hidden></div></div>
      </div>
      <div class="meta-row">${updated ? `<span>更新：${esc(updated)}</span>` : ""}</div>
      <div class="hr"></div>
      <ul class="toc" id="toc">${toc(unreadByChapter(slug))}</ul>
      <button class="btn" id="cont">${prog.started ? "继续读" : "开始读"}　${esc(chapterLabel(nextCh))}</button>
    </div>`;
  const go = (ch) => { location.hash = `#/read/${encodeURIComponent(slug)}/${ch}`; };
  root.querySelector("#cont").addEventListener("click", () => go(nextCh));
  root.querySelector("#toc").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-ch]");
    if (li) go(Number(li.dataset.ch));
  });
  loadBookAnnotations(book, true).then((loaded) => {
    if (!loaded || !isCurrent()) return;
    const c = counts(slug);
    root.querySelector(".meta-row").insertAdjacentHTML("beforeend",
      `<span>划线 ${c.highlight}</span><span>想法 ${c.thought}</span>${c.unread ? `<span style="color:var(--owner)">给你的 ${c.unread}</span>` : ""}`);
    root.querySelector("#toc").innerHTML = toc(unreadByChapter(slug));
  });
  if (!art.cover) coverOf(slug).then(({ cover }) => {
    if (!cover || !isCurrent()) return;
    root.querySelector(".bgart").style.backgroundImage = `url('${cover}')`;
    root.querySelector(".hero").classList.add("has-img");
  });
}
