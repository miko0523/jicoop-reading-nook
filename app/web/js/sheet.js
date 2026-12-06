// 底部抽屉 + 遮罩（手机全宽、桌面居中卡片），全站只有一个
let current = null;

export function openSheet(html, opts = {}) {
  closeSheet();
  const overlay = document.getElementById("overlay");
  const el = document.createElement("div");
  el.className = "sheet" + (opts.className ? " " + opts.className : "");
  el.innerHTML = html;
  document.body.appendChild(el);
  overlay.hidden = false;
  overlay.onclick = () => closeSheet();
  el.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) closeSheet(); });
  current = { el, onClose: opts.onClose };
  return el;
}

export function closeSheet() {
  if (!current) return;
  const { el, onClose } = current;
  current = null;
  el.remove();
  document.getElementById("overlay").hidden = true;
  if (onClose) onClose();
}

export function sheetOpen() { return !!current; }

document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
