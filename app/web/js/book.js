// 书详情页（视觉第二版）：电脑左右两栏——左栏一张信息卡（书名、作者/状态/章数、首句摘录、更新与划线/想法/给你的统计，
// 封面图淡淡模糊印在卡底下，「继续读」按钮在卡里），右栏章节目录（序号、章名、日期、读过/读到这里/N 条给你/新章胶囊）；手机上下排。
// 「← 书架」收进顶栏（app.js 按路由显示）。数据与交互同旧版：打开书 = 新章看过了；目录点哪章进哪章；继续读落在上次停的地方。
import { api } from "./api.js?v=v1";
import { chapterDateLabel, findBook, loadBookAnnotations, serialTag, progressOf, resumeOf, counts, bookUnread, bookStatus } from "./store.js?v=v1";
import { esc, chapterLabel } from "./people.js?v=v1";
import { markChaptersSeen, seenChapterCount } from "./unread.js?v=v1";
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

/** 目录右侧那一格：给你的回复 > 新章（上次来时还没有、也没打开过）> 读到这里 > 读过 */
function tocRight(i, { byCh, prog, opened, newFrom }) {
  if (byCh[i]) return `<span class="badge-new">${byCh[i]} 条给你</span>`;
  if (newFrom !== null && i >= newFrom && !opened.has(i)) return `<span class="badge-new">新章</span>`;
  if (prog.started && i === prog.ch) return `<span class="r">读到这里</span>`;
  if (prog.started && opened.has(i)) return `<span class="r">读过</span>`;
  return "";
}

export async function renderBook(root, slug, isCurrent = () => true) {
  root.innerHTML = `<div class="loading label">翻开中…</div>`;
  const book = await findBook(slug);
  if (!isCurrent()) return;
  if (!book) { root.innerHTML = `<div class="err">没找到这本书。<a href="#/">← 回书架</a></div>`; return; }
  const total = book.chapters.length;
  const before = seenChapterCount(slug); // 先读上次记的章数，目录据此标新章
  markChaptersSeen(slug, total); // 打开书 = 新章看过了（书架上的新章胶囊下次就不再出现）
  const newFrom = before !== null && total > before ? before : null;
  const art = coverSync(slug);
  if (total) api.chapter(slug, 0).then((first) => {
    if (!isCurrent()) return;
    // 取第一段"像正文的"：跳过「主人：」这类称呼行、分隔符和太短的行（否则会把开头的称呼行当成摘要）
    const lines = String(first.text || "").split("\n").map((s) => s.trim()).filter(Boolean);
    const line = lines.find((s) => s.length >= 8 && !/[：:]$/.test(s)) || lines[0] || "";
    const tagline = root.querySelector(".book-hero-quote");
    if (!tagline) return;
    tagline.textContent = line.length > 48 ? line.slice(0, 48) + "…" : line;
    tagline.hidden = !line;
  }).catch(() => {});
  const prog = progressOf(book);
  const tag = serialTag(book);
  const status = bookStatus(book);
  const subParts = [
    book.author ? `${esc(book.author)} 著` : "导入的书",
    tag ? (tag === "连载" ? "连载中" : "已完结") : (status === "finished" ? "读完了" : ""),
    `共 ${total} 章`,
  ].filter(Boolean);
  const updated = book.updated || book.created || "";
  const ctx = { prog, opened: new Set(prog.seen), newFrom, byCh: {} }; // opened：打开过的章，「读过」只认它
  const toc = () => book.chapters.map((title, i) => {
    const cur = prog.started && i === prog.ch;
    return `<li class="${cur ? "cur" : ""}" data-ch="${i}"><span class="tl"><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(title)}${dayTag(book, i)}</span>${tocRight(i, ctx)}</li>`;
  }).join("");
  ctx.byCh = unreadByChapter(slug);
  const resume = resumeOf(book);
  const nextCh = resume !== null ? resume : (prog.started ? prog.ch : 0);
  root.innerHTML = `
    <div class="page-wide book-page">
      <div class="book-layout">
        <aside class="book-left">
          <section class="book-hero paper-grain${art.cover ? " has-img" : ""}">
            <div class="bgart"${art.cover ? ` style="background-image:url('${art.cover}')"` : ""}></div><div class="bgfade"></div>
            <div class="book-hero-body">
              <h1>${esc(book.title)}</h1>
              <div class="sub">${subParts.join("　·　")}</div>
              <div class="book-hero-quote" hidden></div>
              <div class="book-hero-stats">${updated ? `<span>更新：${esc(updated)}</span>` : ""}</div>
              <button type="button" class="btn-primary" id="cont">${prog.started ? "继续读" : "开始读"}　${esc(chapterLabel(nextCh))}</button>
            </div>
          </section>
        </aside>
        <section class="toc-panel">
          <div class="toc-panel-head"><span class="t">章节目录</span><span class="c">${prog.started ? `读到第 ${prog.ch + 1} / ${total} 章` : `共 ${total} 章`}</span></div>
          <ul class="toc toc-list" id="toc">${toc()}</ul>
        </section>
      </div>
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
    root.querySelector(".book-hero-stats").insertAdjacentHTML("beforeend",
      `<span>划线 ${c.highlight}</span><span>想法 ${c.thought}</span>${c.unread ? `<span class="hl-owner">给你的 ${c.unread}</span>` : ""}`);
    ctx.byCh = unreadByChapter(slug);
    root.querySelector("#toc").innerHTML = toc();
  });
  if (!art.known) coverOf(slug).then(({ cover }) => {
    if (!cover || !isCurrent()) return;
    const hero = root.querySelector(".book-hero");
    if (!hero) return;
    hero.querySelector(".bgart").style.backgroundImage = `url('${cover}')`;
    hero.classList.add("has-img");
  });
}
