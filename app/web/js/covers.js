// 可选封面图（9/28 主人第二条反馈）：有图用图，没图退回纯文字封面。
// 封面底图来自 covers/<slug>/cover.png，书脊颜色也从这张图取。
// 书名/作者/进度/书签/标签仍由页面叠加，图里不烧字（9/27 16:10 封面管线定型）。
import { assetURL } from "./runtime.js?v=v1";
const resolved = new Map();
const pending = new Map();

function probe(url) {
  return new Promise((res) => {
    const img = new Image();
    img.fetchPriority = "low";
    img.onload = () => res(img);
    img.onerror = () => res(null);
    img.src = url;
  });
}

export function coverOf(slug) {
  if (resolved.has(slug)) return Promise.resolve(resolved.get(slug));
  if (pending.has(slug)) return pending.get(slug);
  const url = assetURL(`covers/${encodeURIComponent(slug)}/cover.png`);
  const p = probe(url).then((image) => {
    const art = { cover: image ? url : null, image };
    resolved.set(slug, art);
    pending.delete(slug);
    return art;
  });
  pending.set(slug, p);
  return p;
}

/** 已探测过才有值；没探测过按没图处理 */
export function coverSync(slug) {
  return resolved.get(slug) || { cover: null, image: null };
}
