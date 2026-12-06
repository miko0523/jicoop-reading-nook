// 上传书：走同源 POST upload（X-Filename 头 + 原始 txt 体），CSRF 由运行基址模块补齐。
import { api } from "./api.js?v=v1";
import { esc, toast } from "./people.js?v=v1";
import { loadAll } from "./store.js?v=v1";

export async function renderUpload(root) {
  root.innerHTML = `
    <div class="page">
      <a class="back" href="#/">← 书架</a>
      <div class="page-head"><div><div class="label">上传</div><h1>传一本书</h1>
        <div class="sub">只收 .txt；章节按"第N章"一类的标题自动切。</div></div></div>
      <div id="gate" class="none">看看这台机器能不能传…</div>
      <section id="form" hidden>
        <label class="drop" id="drop">
          <input type="file" id="file" accept=".txt,text/plain" hidden>
          <span class="serif" id="drop-text">点这里选一个 txt，或把文件拖进来</span>
        </label>
        <button class="btn" id="go" disabled>传上去</button>
        <div class="hint" id="st"></div>
      </section>
    </div>`;
  const gate = root.querySelector("#gate"), form = root.querySelector("#form");
  const ok = await api.uploadAvailable();
  if (!ok) {
    gate.innerHTML = `<div class="locked"><div class="serif" style="font-size:18px">上传现在锁着</div>
      <div class="hint">上传需要主人会话；匿名访问保持只读。</div></div>`;
    return;
  }
  gate.hidden = true; form.hidden = false;
  const input = root.querySelector("#file"), go = root.querySelector("#go"), st = root.querySelector("#st"), dropText = root.querySelector("#drop-text");
  let file = null;
  const pick = (f) => {
    if (!f) return;
    if (!/\.txt$/i.test(f.name)) { toast("只收 .txt"); return; }
    file = f; dropText.textContent = `${f.name}（${(f.size / 1024).toFixed(0)} KB）`; go.disabled = false;
  };
  input.addEventListener("change", () => pick(input.files[0]));
  const drop = root.querySelector("#drop");
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); pick(e.dataTransfer.files[0]); });
  go.addEventListener("click", async () => {
    if (!file) return;
    go.disabled = true; st.textContent = "上传中…";
    try {
      const j = await api.upload(file);
      if (!j.ok) { st.textContent = `✗ ${j.error || "没传上"}`; go.disabled = false; return; }
      st.innerHTML = `✓ 已入库：《${esc(j.title)}》，${j.count} 章　<a href="#/book/${encodeURIComponent(j.slug)}" style="text-decoration:underline">去看看 →</a>`;
      file = null; dropText.textContent = "再传一本？"; input.value = "";
      await loadAll(true);
    } catch (e) {
      st.textContent = e.status === 401 ? "✗ 上传锁着：需要主人身份，请先登录" : `✗ 没传上（${e.message}）`;
      go.disabled = false;
    }
  });
}
