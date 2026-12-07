// 章节横幅插图 + 章节语音播放器（，2026-09-30）
// 素材约定：
//   app/web/covers/<slug>/chapters/<N>.json   {"banner": "banner.png"|null, "audio": [{"src","dur"}]}
//   图片/音频放在同级 <N>/ 目录里；取 URL 照 covers.js 用 assetURL()。
//   json 404 或解析失败 = 这一章没图没语音，页面照常，不弹错。
// （10/2）：清单可选字段 images（正文插图）原样带出给 reader.js 归位（read-figures.js），
//   本模块不解释它；openLightbox 导出给正文插图复用。
// 只做前端展示；上传服务器/部署不归本模块，本模块不联网、不部署。
import { assetURL } from "./runtime.js?v=v2";

const IDLE_MS = 5000;             // 播放中 5 秒不碰 → 缩回圆钮
const RING_C = 2 * Math.PI * 15;  // 圆钮进度环周长（r=15）
const cache = {};                 // `${slug}/${ch}` → { banner, audio }

function chapterBase(slug, ch) {
  return `${assetURL(`covers/${encodeURIComponent(slug)}/chapters`)}/${ch}`;
}

/** 读一章的媒体清单；没有/坏了都返回空的 {banner:null, audio:[], images:[]}（base = 章素材目录 URL） */
export async function loadChapterMedia(slug, ch) {
  const key = `${slug}/${ch}`;
  if (cache[key]) return cache[key];
  const dir = chapterBase(slug, ch);
  const media = { banner: null, audio: [], images: [], base: dir };
  try {
    const r = await fetch(`${dir}.json`, { credentials: "same-origin" });
    if (r.ok) {
      const j = await r.json();
      if (j && typeof j === "object") {
        if (Array.isArray(j.images)) media.images = j.images;
        if (j.banner) media.banner = `${dir}/${String(j.banner)}`;
        if (Array.isArray(j.audio)) {
          for (const a of j.audio) {
            if (!a || !a.src) continue;
            const d = Number(a.dur);
            media.audio.push({ src: `${dir}/${String(a.src)}`, dur: Number.isFinite(d) && d > 0 ? d : 0 });
          }
        }
      }
    }
  } catch (e) { /* 404 / 坏 json：当没图没语音 */ }
  cache[key] = media;
  return media;
}

const ICON_PLAY = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.6v10.8L13.8 8z"></path></svg>`;
const ICON_PAUSE = `<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3.6" y="2.8" width="3.2" height="10.4"></rect><rect x="9.2" y="2.8" width="3.2" height="10.4"></rect></svg>`;

function mmss(s) {
  s = Math.max(0, Math.floor(Number(s) || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function playerHtml() {
  return `<div class="pm">
    <button type="button" class="pm-play" aria-label="播放">
      <svg class="pm-ring" viewBox="0 0 36 36" aria-hidden="true">
        <circle class="pm-ring-bg" cx="18" cy="18" r="15"></circle>
        <circle class="pm-ring-fg" cx="18" cy="18" r="15"></circle>
      </svg>
      <span class="pm-ico"></span>
    </button>
    <div class="pm-bar">
      <button type="button" class="pm-toggle" aria-label="播放/暂停"></button>
      <span class="pm-seg"></span>
      <input class="pm-range" type="range" min="0" max="1" step="0.1" value="0" aria-label="进度">
      <span class="pm-time"></span>
    </div>
  </div>`;
}

export function openLightbox(src) {
  const el = document.createElement("div");
  el.className = "banner-lightbox";
  el.innerHTML = `<button type="button" class="lb-close" aria-label="关闭">×</button><img alt="">`;
  el.querySelector("img").src = src;
  el.addEventListener("click", (e) => {
    if (e.target === el || e.target.closest(".lb-close")) el.remove();
  });
  document.body.appendChild(el);
}

function resumeKey(slug, ch) { return `rc-audio:${slug}:${ch}`; }

function readResume(slug, ch) {
  try {
    const v = JSON.parse(localStorage.getItem(resumeKey(slug, ch)) || "null");
    if (!v || typeof v !== "object") return null;
    const seg = Number(v.seg), t = Number(v.t);
    if (!Number.isFinite(seg) || seg < 0 || !Number.isFinite(t) || t < 0) return null;
    return { seg, t };
  } catch (e) { return null; }
}

function writeResume(slug, ch, seg, t) {
  try { localStorage.setItem(resumeKey(slug, ch), JSON.stringify({ seg, t })); } catch (e) { /* 隐私模式：只在本次生效 */ }
}

/**
 * 把一章的横幅 + 语音播放器挂进 host（阅读页标题下面那个空容器）。
 * @returns {{dispose:() => void}} 离开阅读页/换章时调用，停止播放并落一次续播位置。
 */
export function mountChapterMedia(host, { slug, ch, media }) {
  const list = Array.isArray(media.audio) ? media.audio : [];
  const durs = list.map((a) => (Number(a.dur) > 0 ? Number(a.dur) : 0));
  let total = durs.reduce((s, d) => s + d, 0);
  const hasBanner = !!media.banner;
  const hasAudio = list.length > 0;

  host.innerHTML = (hasBanner ? `<div class="chap-banner"><img class="banner-img" alt="">` : "")
    + (hasAudio ? playerHtml() : "")
    + (hasBanner ? `</div>` : "");
  const bannerImg = host.querySelector(".banner-img");
  if (bannerImg) bannerImg.src = media.banner;
  if (!hasAudio) {
    if (bannerImg) bannerImg.addEventListener("click", () => openLightbox(media.banner));
    return { dispose() {} };
  }

  const pm = host.querySelector(".pm");
  const pmPlay = pm.querySelector(".pm-play");
  const pmIco = pm.querySelector(".pm-ico");
  const ringFg = pm.querySelector(".pm-ring-fg");
  const pmToggle = pm.querySelector(".pm-toggle");
  const pmSeg = pm.querySelector(".pm-seg");
  const pmRange = pm.querySelector(".pm-range");
  const pmTime = pm.querySelector(".pm-time");
  ringFg.style.strokeDasharray = String(RING_C);

  const audio = new Audio();
  audio.preload = "metadata";
  audio.setAttribute("playsinline", "");

  // 没图时播放条常驻（expanded 恒真）；有图时默认缩成圆钮
  let seg = 0, playing = false, expanded = !hasBanner, started = false, dragging = false, disposed = false;
  let pendingOffset = 0, idleTimer = 0, lastSave = 0;
  let playAttempt = 0;

  const saved = readResume(slug, ch);
  if (saved && saved.seg < list.length) { seg = saved.seg; pendingOffset = saved.t; }
  const resumable = !!(saved && saved.seg < list.length && (saved.seg > 0 || saved.t > 1));

  const durOf = (i) => (durs[i] > 0 ? durs[i] : 0);
  const prefix = (i) => { let s = 0; for (let k = 0; k < i; k++) s += durOf(k); return s; };

  function position() {
    if (!audio.src) return prefix(seg) + Math.min(pendingOffset, durOf(seg));
    return prefix(seg) + Math.min(audio.currentTime || 0, durOf(seg));
  }

  function render() {
    const pos = position();
    const ratio = total > 0 ? Math.max(0, Math.min(1, pos / total)) : 0;
    if (pmIco) pmIco.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
    if (pmToggle) pmToggle.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
    if (pmSeg) pmSeg.textContent = resumable && !started && !playing ? `继续 ${seg + 1}/${list.length}` : `${seg + 1}/${list.length}`;
    if (pmTime) pmTime.textContent = `${mmss(pos)} / ${mmss(total)}`;
    if (pmRange) {
      pmRange.max = String(Math.max(0.1, total));
      if (!dragging) pmRange.value = String(Math.min(pos, Math.max(0.1, total)));
    }
    if (ringFg) ringFg.style.strokeDashoffset = String(RING_C * (1 - ratio));
    pm.classList.toggle("expanded", expanded);
  }

  function resetIdle() {
    clearTimeout(idleTimer);
    if (!hasBanner || !expanded || !playing) return;
    idleTimer = setTimeout(() => { expanded = false; render(); }, IDLE_MS);
  }

  function saveNow() {
    if (!audio.src) return;
    writeResume(slug, ch, seg, Math.min(audio.currentTime || 0, durOf(seg) || audio.currentTime || 0));
  }

  function play() {
    const attempt = ++playAttempt;
    audio.play().catch(() => {
      if (disposed || attempt !== playAttempt) return;
      playing = false;
      render();
    });
  }

  audio.addEventListener("loadedmetadata", () => {
    if (!durs[seg] && Number.isFinite(audio.duration)) {
      durs[seg] = audio.duration;
      total = durs.reduce((s, d) => s + d, 0);
    }
    if (pendingOffset > 0) {
      try { audio.currentTime = pendingOffset; } catch (e) { /* ignore */ }
    }
    pendingOffset = 0;
    render();
  });

  function loadSegment(i, offset, autoplay) {
    if (i < 0 || i >= list.length) return;
    playAttempt++;
    seg = i;
    pendingOffset = offset;
    audio.src = list[i].src;
    // 首次播放在点击回调内调用 play，避免等待元数据丢失 Safari 的用户手势。
    if (autoplay) play();
  }

  function atEnd() {
    return seg === list.length - 1 && audio.src && durOf(seg) > 0 && (audio.currentTime || 0) >= durOf(seg) - 0.4;
  }

  function toggle() {
    if (disposed) return;
    started = true;
    if (playing) {
      playAttempt++;
      audio.pause();
      playing = false;
      saveNow();
    } else {
      playing = true;
      if (!audio.src || audio.error) loadSegment(seg, pendingOffset, true);
      else if (atEnd()) loadSegment(0, 0, true);
      else play();
    }
    if (hasBanner) expanded = true; // 有图：开播即展开播放条
    render();
    resetIdle();
  }

  function seekTo(overall) {
    overall = Math.max(0, Math.min(total, overall));
    let s = 0;
    while (s < list.length - 1 && overall >= prefix(s) + durOf(s) - 0.001) s++;
    const off = Math.max(0, overall - prefix(s));
    if (!audio.src || s !== seg) loadSegment(s, off, playing);
    else { try { audio.currentTime = off; } catch (e) { /* ignore */ } render(); }
  }

  pmPlay.addEventListener("click", toggle);
  pmToggle.addEventListener("click", toggle);
  pmRange.addEventListener("pointerdown", () => { dragging = true; resetIdle(); });
  pmRange.addEventListener("input", () => {
    dragging = true;
    if (pmTime) pmTime.textContent = `${mmss(Number(pmRange.value))} / ${mmss(total)}`;
  });
  const endDrag = () => { if (dragging) { dragging = false; seekTo(Number(pmRange.value)); resetIdle(); } };
  pmRange.addEventListener("change", endDrag);
  pmRange.addEventListener("pointerup", endDrag);

  audio.addEventListener("timeupdate", () => {
    if (!dragging) render();
    const now = Date.now();
    if (now - lastSave > 1500) { lastSave = now; saveNow(); }
  });
  audio.addEventListener("play", () => { playing = true; render(); resetIdle(); });
  audio.addEventListener("pause", () => { playing = false; render(); });
  audio.addEventListener("ended", () => {
    if (seg + 1 < list.length) loadSegment(seg + 1, 0, true);
    else { playing = false; saveNow(); render(); }
  });

  if (bannerImg) {
    bannerImg.addEventListener("click", () => {
      if (playing) { expanded = true; render(); resetIdle(); } // 播放中点图 = 展开播放条
      else openLightbox(media.banner);                          // 不在播：点图看大图
    });
  }

  const onHash = () => { if (!location.hash.startsWith("#/read/")) dispose(); };
  function dispose() {
    if (disposed) return;
    disposed = true;
    clearTimeout(idleTimer);
    saveNow();
    window.removeEventListener("hashchange", onHash);
    try { audio.pause(); } catch (e) { /* ignore */ }
    try { audio.removeAttribute("src"); audio.load(); } catch (e) { /* ignore */ }
  }
  window.addEventListener("hashchange", onHash);

  render();
  return { dispose };
}
