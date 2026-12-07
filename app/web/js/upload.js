// 上传书（添书页右栏「自己传」）：走同源 POST upload（X-Filename 头 + 原始 txt 体），CSRF 由运行基址模块补齐。
// 视觉第二版：从单独的 #/upload 页收进添书页（add.js），逻辑不变：先空体 POST 探主人写权，
// 能传 → 选 txt / 拖拽 → 传上去 → 入库提示 + 「去看看」；不能传 → 公网锁定态。
import { api } from "./api.js?v=v1";
import { esc, toast } from "./people.js?v=v1";
import { loadAll } from "./store.js?v=v1";

/** 四段与 topics.js 同序（标题 / 说明 / 输入区 / 主按钮），添书页靠它左右对齐 */
export function uploadCardHtml() {
  return `<section class="add-card add-upload" id="add-upload" data-block="upload">
    <div class="add-head"><h2>自己传</h2><span class="note">上传 txt</span></div>
    <p class="add-desc">只收 .txt；章节按「第N章」一类的标题自动切分，入库后放进书架「导入的书」。</p>
    <div class="add-input">
      <div id="gate" class="gate-box">看看这台机器能不能传…</div>
      <label class="drop" id="drop" hidden>
        <input type="file" id="file" accept=".txt,text/plain" hidden>
        <span class="drop-main" id="drop-text">点这里选一个 txt，或把文件拖进来</span>
        <span class="drop-sub">入库后自动进入「导入的书」，默认与纸书模式都能读</span>
      </label>
    </div>
    <div class="add-action" id="form" hidden>
      <button type="button" class="btn-primary" id="go" disabled>传上去</button>
      <div class="hint" id="st"></div>
    </div>
  </section>`;
}

export async function mountUpload(card) {
  const $ = (sel) => card.querySelector(sel);
  const gate = $("#gate"), form = $("#form"), drop = $("#drop");
  const ok = await api.uploadAvailable();
  if (!card.isConnected) return;
  if (!ok) {
    gate.outerHTML = `<div class="locked-box paper-grain"><div class="lk-title">上传现在锁着</div>
      <div class="lk-text">上传需要主人会话；匿名访问保持只读。</div></div>`;
    return;
  }
  gate.hidden = true; drop.hidden = false; form.hidden = false;
  drop.classList.add("paper-grain");
  const input = $("#file"), go = $("#go"), st = $("#st"), dropText = $("#drop-text");
  let file = null;
  const pick = (f) => {
    if (!f) return;
    if (!/\.txt$/i.test(f.name)) { toast("只收 .txt"); return; }
    file = f; dropText.textContent = `${f.name}（${(f.size / 1024).toFixed(0)} KB）`; go.disabled = false;
  };
  input.addEventListener("change", () => pick(input.files[0]));
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); pick(e.dataTransfer.files[0]); });
  go.addEventListener("click", async () => {
    if (!file) return;
    go.disabled = true; st.textContent = "上传中…";
    try {
      const j = await api.upload(file);
      if (!j.ok) { st.textContent = `✗ ${j.error || "没传上"}`; go.disabled = false; return; }
      st.innerHTML = `✓ 已入库：《${esc(j.title)}》，${j.count} 章　<a href="#/book/${encodeURIComponent(j.slug)}">去看看 →</a>`;
      file = null; dropText.textContent = "再传一本？"; input.value = "";
      await loadAll(true);
    } catch (e) {
      st.textContent = e.status === 401 ? "✗ 上传锁着：需要主人身份，请先登录" : `✗ 没传上（${e.message}）`;
      go.disabled = false;
    }
  });
}
