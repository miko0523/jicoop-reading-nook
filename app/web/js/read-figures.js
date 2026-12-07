// 正文插图（，2026-10-02）：章节清单里的 images 按 after_p 归位，拼成跟在原句后面的 <figure>。
// 清单约定（后端 chapter_media / media_tx）：images = [{after_p, src, w, h}]，after_p = 图跟在第几段后面
// （与 reader.js 切段同口径：按 \n 切、trim、丢空行后的 0 基序号；-1 = 章首），src 相对章素材目录（img/NN.ext）。
// 纯函数：不碰 DOM、不联网，方便以后单测。<figure> 不带 data-pi、不进 ctx.paras——批注的段落序号一格不变。
import { esc } from "./people.js?v=v2";

const SRC_RE = /^[\w-]+(?:\/[\w-]+)*\.(?:png|jpe?g|webp)$/i; // 只认后端起的名字形状，不收 .. / 绝对路径 / 协议
const isDim = (v) => Number.isInteger(v) && v > 0;

/**
 * 把插图按段落归位。
 * @param {Array} images 清单原样
 * @param {number} nParas 本章段数
 * @param {string} base 章素材目录 URL（…/covers/<slug>/chapters/<N>）
 * @returns {Array<Array<{src,w,h}>>} 长度 nParas+1：[0] = 章首，[i+1] = 第 i 段后面；每格保持清单顺序（同锚多图按上传顺序）。
 * 坏项（after_p 不是 -1..nParas-1 的整数、src 缺失或形状不对、w/h 不是正整数）跳过并 console.warn，不放错位置。
 */
export function placeFigures(images, nParas, base) {
  const slots = Array.from({ length: Math.max(0, nParas) + 1 }, () => []);
  if (!Array.isArray(images)) return slots;
  images.forEach((it, k) => {
    const ok = it && typeof it === "object" && Number.isInteger(it.after_p) && it.after_p >= -1 && it.after_p < nParas
      && typeof it.src === "string" && SRC_RE.test(it.src) && isDim(it.w) && isDim(it.h);
    if (!ok) { console.warn(`[正文插图] 清单第 ${k + 1} 项不合法（共 ${nParas} 段），已忽略`, it); return; }
    slots[it.after_p + 1].push({ src: `${base}/${it.src}`, w: it.w, h: it.h });
  });
  return slots;
}

/** 一格里的图 → HTML。width/height 先占好位置（懒加载没到时进度恢复不偏），点开大图由 reader.js 接。 */
export function figuresHtml(slot) {
  return (slot || []).map((f) => `<figure class="read-fig"><img src="${esc(f.src)}" width="${f.w}" height="${f.h}" loading="lazy" alt=""></figure>`).join("");
}
