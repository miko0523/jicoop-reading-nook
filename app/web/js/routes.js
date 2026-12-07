// 路由表（纯函数，app.js 用、测试直接测）：hash → 页面名 / 顶栏高亮哪一格 / 添书页定位到哪一块。
// 视觉第二版：选题、上传合并成添书（#/add）；旧地址 #/topics、#/upload 继续可用，落到添书页并定位到对应那一块。

// 顶栏导航高亮：书详情归「书架」，旧的选题/上传地址归「添书」
const NAV_OF = { book: "shelf", topics: "add", upload: "add" };

export function parse(hash) {
  const raw = String(hash || "").replace(/^#/, "") || "/";
  const [path, qs = ""] = raw.split("?");
  const query = {};
  for (const kv of qs.split("&")) { if (!kv) continue; const [k, v = ""] = kv.split("="); query[decodeURIComponent(k)] = decodeURIComponent(v); }
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  return { parts, query };
}

/** parts → { page, nav, focus }；focus 是添书页要定位的那一块（"topics" | "upload" | null） */
export function routeOf(parts) {
  const page = parts.length === 0 ? "shelf" : parts[0];
  const focus = page === "topics" || page === "upload" ? page : null;
  return { page, nav: NAV_OF[page] || page, focus };
}
