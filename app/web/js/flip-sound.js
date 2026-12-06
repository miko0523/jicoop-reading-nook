// 翻页声：WebAudio 现场合成，不带任何音频文件（取自同作者的独立纸书阅读器 paper/flip-sound.js，MIT）。
// 一小段白噪声 → 由高到低扫频的带通滤波（纸面擦过的“唰”）+ 一个很轻的低频收尾（纸落下的“嗒”），约 220ms。
// 浏览器要求先有用户手势才能出声，所以 AudioContext 等第一次点按 / 按键时才创建。
// 想用自己的音效：调用 setFlipSoundFile(地址)（mp3 / ogg / wav / m4a 等浏览器能解码的格式）。
// 本项目里由 config.json 的 flip_sound_url 经 /api/members 下发，纸书阅读器挂载时传进来；只收本站路径。
// 文件在第一次手势后下载并解码；下载或解码失败会在控制台提示一次，然后继续用合成声。

let ctx = null;
let noiseBuf = null;
let unlockBound = false;
let customUrl = "";
let customBuf = null;
let customLoading = null;

/** 指定自定义翻页音效文件；传空字符串恢复合成声 */
export function setFlipSoundFile(url) {
  customUrl = String(url || "").trim();
  customBuf = null;
  customLoading = null;
  if (ctx && customUrl) loadCustom();
}

function loadCustom() {
  if (!ctx || !customUrl || customBuf || customLoading) return;
  const url = customUrl;
  customLoading = fetch(url)
    .then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.arrayBuffer();
    })
    .then((data) => new Promise((resolve, reject) => {
      // 老 Safari 只支持回调式 decodeAudioData
      const p = ctx.decodeAudioData(data, resolve, reject);
      if (p && typeof p.then === "function") p.then(resolve, reject);
    }))
    .then((buf) => { if (url === customUrl) customBuf = buf; })
    .catch((err) => {
      if (url === customUrl) console.warn(`[纸书模式] 翻页音效 ${url} 载入失败，改用合成声：`, err);
    });
}

function createContext() {
  if (ctx) return ctx;
  const AC = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
  if (!AC) return null;
  try {
    ctx = new AC();
  } catch (e) {
    ctx = null;
  }
  return ctx;
}

function getNoise(ac) {
  if (noiseBuf && noiseBuf.sampleRate === ac.sampleRate) return noiseBuf;
  const len = Math.floor(ac.sampleRate * 0.3);
  noiseBuf = ac.createBuffer(1, len, ac.sampleRate);
  const data = noiseBuf.getChannelData(0);
  // 粉一点的噪声（一阶低通过的白噪声）比纯白噪声更像纸，不那么刺
  let last = 0;
  for (let i = 0; i < len; i++) {
    const white = Math.random() * 2 - 1;
    last = 0.82 * last + 0.18 * white;
    data[i] = last * 2.4 + white * 0.25;
  }
  return noiseBuf;
}

function onFirstGesture() {
  const ac = createContext();
  if (ac && ac.state === "suspended") ac.resume().catch(() => {});
  loadCustom();
  document.removeEventListener("pointerdown", onFirstGesture, true);
  document.removeEventListener("keydown", onFirstGesture, true);
  unlockBound = false;
}

/** 挂上“首次手势解锁”。可重复调用，只挂一次。 */
export function armFlipSound() {
  if (ctx || unlockBound || typeof document === "undefined") return;
  unlockBound = true;
  document.addEventListener("pointerdown", onFirstGesture, { capture: true, passive: true });
  document.addEventListener("keydown", onFirstGesture, { capture: true });
}

/** 播一次翻页声。还没有用户手势、浏览器不支持或静音时什么都不做。 */
export function playFlipSound({ volume = 0.55 } = {}) {
  if (!ctx) return;
  try {
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    if (customBuf) {
      const src = ctx.createBufferSource();
      src.buffer = customBuf;
      const gain = ctx.createGain();
      gain.gain.value = Math.min(1, volume / 0.55);
      src.connect(gain).connect(ctx.destination);
      src.start();
      return;
    }
    const t0 = ctx.currentTime + 0.005;
    const dur = 0.2 + Math.random() * 0.04;

    // 主体：带通扫频的“唰”
    const src = ctx.createBufferSource();
    src.buffer = getNoise(ctx);
    src.playbackRate.value = 0.92 + Math.random() * 0.16;
    const band = ctx.createBiquadFilter();
    band.type = "bandpass";
    band.Q.value = 0.9;
    band.frequency.setValueAtTime(4200, t0);
    band.frequency.exponentialRampToValueAtTime(700, t0 + dur);
    const high = ctx.createBiquadFilter();
    high.type = "highpass";
    high.frequency.value = 260;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(volume, t0 + 0.018);
    gain.gain.setValueAtTime(volume * 0.85, t0 + dur * 0.35);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    src.connect(band).connect(high).connect(gain).connect(ctx.destination);
    src.start(t0, Math.random() * 0.05, dur + 0.02);

    // 收尾：很轻的低频“嗒”
    const tap = ctx.createBufferSource();
    tap.buffer = getNoise(ctx);
    const low = ctx.createBiquadFilter();
    low.type = "lowpass";
    low.frequency.value = 420;
    const tapGain = ctx.createGain();
    const t1 = t0 + dur * 0.72;
    tapGain.gain.setValueAtTime(0.0001, t1);
    tapGain.gain.exponentialRampToValueAtTime(volume * 0.5, t1 + 0.008);
    tapGain.gain.exponentialRampToValueAtTime(0.0001, t1 + 0.06);
    tap.connect(low).connect(tapGain).connect(ctx.destination);
    tap.start(t1, 0.1, 0.07);
  } catch (e) {
    /* 出不了声不影响翻页 */
  }
}
