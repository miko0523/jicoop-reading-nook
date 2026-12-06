// 书脊取色（返修三，9/28 主人拍）：书脊不放插画，改成"封面主色从顶部往下渐变到 50% 消失"。
// 做法：封面图缩到 64×96 的 canvas 统计颜色 → 排除奶白/白/浅灰底色（亮度 > 85% 且 HSV 饱和度 < 20%；
//       奶白 (245,239,227) 在 HSL 里饱和度虚高，所以按 HSV 判）→ 先在"有颜色"的像素里按色相分 12 桶取最大桶
//       （试跑封面多是线稿+一小块物件，纯 RGB 分桶会被阴影灰吃掉；有色像素不足 12 个才退回 RGB 8 级分桶取最大桶）
//       → 桶内均色转 HSL → 饱和度 ×0.5、亮度夹到 60–75%（保证书名可读）。
// 只读同源封面（/v2/covers/...），CSP 不放宽，canvas 不会被污染。
// 结果按封面 url 缓存：内存 + localStorage（nook_v2_spinecolor）。
// TODO（封面管线）：出图时可顺手预算这个颜色写进产物（如 covers/<slug>/color.json 或 meta），前端优先用预算值——
//       书架直接复用封面探测已解码的图片。
const KEY = "nook_v2_spinecolor";
const mem = new Map();

function readCache() { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { return {}; } }
function writeCache(map) { try { localStorage.setItem(KEY, JSON.stringify(map)); } catch (e) { /* ignore */ } }

function rgbToHsl(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min, s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, s, l];
}

/** 从已加载的 <img> 算主色；没有可用像素（整张都是底色）返回 null */
export function pickColor(img) {
  const W = 64, H = 96;
  const cv = document.createElement("canvas"); cv.width = W; cv.height = H;
  const cx = cv.getContext("2d", { willReadFrequently: true });
  cx.drawImage(img, 0, 0, W, H);
  let data;
  try { data = cx.getImageData(0, 0, W, H).data; } catch (e) { return null; } // 跨域污染时读不了
  const buckets = new Map(); // RGB 8 级桶 key → {n, r, g, b}
  const hues = new Map();    // 色相 12 桶（只收有颜色的像素）
  const add = (map, key, r, g, b) => { const k = map.get(key) || { n: 0, r: 0, g: 0, b: 0 }; k.n++; k.r += r; k.g += g; k.b += b; map.set(key, k); };
  for (let i = 0; i < data.length; i += 4) {
    const r = data[i], g = data[i + 1], b = data[i + 2], a = data[i + 3];
    if (a < 128) continue;
    const [h, , l] = rgbToHsl(r, g, b);
    const mx = Math.max(r, g, b), sv = mx ? (mx - Math.min(r, g, b)) / mx : 0;
    if (l > 0.85 && sv < 0.2) continue;         // 奶白 / 白 / 浅灰底色
    add(buckets, ((r >> 5) << 6) | ((g >> 5) << 3) | (b >> 5), r, g, b);
    if (sv >= 0.25 && l > 0.15 && l < 0.85) add(hues, Math.floor(h / 30) % 12, r, g, b);
  }
  const biggest = (map) => { let best = null; for (const k of map.values()) if (!best || k.n > best.n) best = k; return best; };
  let best = biggest(hues);
  if (!best || best.n < 12) best = biggest(buckets); // 线稿类封面几乎没有色块：退回 RGB 最大桶（多半是灰调）
  if (!best || best.n < 8) return null; // 几乎没有非底色像素：当没主色
  const [h, s, l] = rgbToHsl(best.r / best.n, best.g / best.n, best.b / best.n);
  const s2 = s * 0.5, l2 = Math.min(0.75, Math.max(0.6, l));
  return `hsl(${Math.round(h)}, ${Math.round(s2 * 100)}%, ${Math.round(l2 * 100)}%)`;
}

/** 封面 url → 书脊主色（hsl 字符串）或 null。precomputed 为管线预算值时直接用 */
export function dominantColor(url, precomputed = null, image = null) {
  if (precomputed) return Promise.resolve(precomputed);
  if (mem.has(url)) return mem.get(url);
  const cached = readCache();
  if (url in cached) { const p = Promise.resolve(cached[url]); mem.set(url, p); return p; }
  const p = new Promise((res) => {
    const use = (img) => {
      const c = pickColor(img);
      const map = readCache(); map[url] = c; writeCache(map);
      res(c);
    };
    if (image) { use(image); return; }
    const img = new Image();
    img.onload = () => use(img);
    img.onerror = () => res(null);
    img.src = url;
  });
  mem.set(url, p);
  return p;
}
