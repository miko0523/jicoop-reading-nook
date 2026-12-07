// 纸书卷页几何（12/6 从 paper-reader.js 按职责拆出，算法与样式写入逐字未改）：
// 给定翻起点算折线，写卷起页 / 背面 / 投影 / 页边阴影的 clip-path、transform 与渐变。
// 只写传进来的这几个元素的 style，不读也不改阅读器状态。

export function clipRectByHalfPlane(w, h, mx, my, nx, ny) {
  const rect = [[0, 0], [w, 0], [w, h], [0, h]];
  const out = [];
  for (let i = 0; i < rect.length; i++) {
    const a = rect[i], b = rect[(i + 1) % rect.length];
    const da = (a[0] - mx) * nx + (a[1] - my) * ny;
    const db = (b[0] - mx) * nx + (b[1] - my) * ny;
    if (da >= 0) out.push(a);
    if ((da >= 0 && db < 0) || (da < 0 && db >= 0)) {
      const t = da / (da - db);
      out.push([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]);
    }
  }
  return out;
}

export function polyToCss(pts) {
  if (!pts.length) return "polygon(0 0, 0 0, 0 0)";
  return "polygon(" + pts.map((p) => `${p[0].toFixed(2)}px ${p[1].toFixed(2)}px`).join(", ") + ")";
}

/** 手机单页卷页：els = { front, backPlane, underShadow, frontEdge, backShade }；W/H 为纸页尺寸；返回卷起进度 t */
export function drawMobileCurl(els, W, H, fx, fy, startY, night) {
  const { front: mCurlFront, backPlane: mCurlBackPlane, underShadow: mCurlUnderShadow, frontEdge: mCurlFrontEdge, backShade: mCurlBackShade } = els;
  const clampedX = Math.max(0, Math.min(W, fx));
  const t = (W - clampedX) / W;
  let px = W - 2 * W * (0.52 * t + 0.48 * t * t);
  const lift = Math.max(0, (startY - fy) * 0.72) + Math.sin(Math.min(1, t) * Math.PI) * 34;
  let py = H - Math.max(8 * Math.min(1, t * 4), Math.min(H * 0.44, lift));
  const maxDiag = Math.hypot(W, H) - 1;
  const dTop = Math.hypot(px, py);
  if (dTop > maxDiag) { const k = maxDiag / dTop; px *= k; py *= k; }
  if (py > H - 0.5) py = H - 0.5;
  if (px > W - 1.5) px = W - 1.5;

  const vx = px - W, vy = py - H, len = Math.hypot(vx, vy);
  if (len < 1.5) {
    mCurlFront.style.clipPath = "none";
    mCurlBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
    mCurlUnderShadow.style.opacity = "0";
    mCurlFrontEdge.style.opacity = "0";
    return t;
  }
  const nx = vx / len, ny = vy / len, mx = (W + px) * 0.5, my = (H + py) * 0.5;
  mCurlFront.style.clipPath = polyToCss(clipRectByHalfPlane(W, H, mx, my, nx, ny));
  const a = 1 - 2 * nx * nx, b = -2 * nx * ny, d = 1 - 2 * ny * ny, dot = mx * nx + my * ny;
  mCurlBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(W, H, mx, my, -nx, -ny));
  mCurlBackPlane.style.transform = `matrix(${a.toFixed(6)},${b.toFixed(6)},${b.toFixed(6)},${d.toFixed(6)},${(2 * dot * nx).toFixed(2)},${(2 * dot * ny).toFixed(2)})`;
  const angleDeg = Math.atan2(-ny, -nx) * 180 / Math.PI;
  const s = Math.sin(Math.max(0, Math.min(1, t)) * Math.PI);
  const castW = Math.round(32 + 34 * s);
  const underAlpha = (night ? 0.62 : 0.36) * Math.min(1, s * 1.4);
  mCurlUnderShadow.style.opacity = "1";
  mCurlUnderShadow.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1200px)`;
  mCurlUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "38,26,12"},${underAlpha.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "38,26,12"},${(underAlpha * 0.42).toFixed(3)}) ${Math.round(castW * 0.44)}px, transparent ${castW}px)`;
  const frontAlpha = (night ? 0.24 : 0.10) * s;
  mCurlFrontEdge.style.opacity = "1";
  mCurlFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1200px)`;
  mCurlFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "48,34,18"},${frontAlpha.toFixed(3)}) 0px, transparent 16px)`;
  const curlDepth = Math.max(26, Math.min(145, len * 0.48));
  mCurlBackShade.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1200px)`;
  mCurlBackShade.style.background = !night
    ? `linear-gradient(90deg, rgba(48,36,20,${(0.24 * s + 0.05).toFixed(3)}) 0px, rgba(255,253,246,${(0.46 * s + 0.08).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(255,252,244,${(0.16 * s).toFixed(3)}) ${Math.round(curlDepth * 0.62)}px, rgba(58,42,22,${(0.12 * s).toFixed(3)}) ${Math.round(curlDepth)}px, rgba(58,42,22,${(0.05 * s).toFixed(3)}) 100%)`
    : `linear-gradient(90deg, rgba(0,0,0,${(0.44 * s + 0.08).toFixed(3)}) 0px, rgba(242,232,212,${(0.10 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.30)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.64)}px, rgba(0,0,0,${(0.22 * s).toFixed(3)}) ${Math.round(curlDepth)}px, rgba(0,0,0,${(0.12 * s).toFixed(3)}) 100%)`;
  return t;
}

/** 电脑双页卷页：dir = next|prev；SP_W 半页宽、SP_H 书高；els 同上（桌面那套元素）；返回进度 u */
export function drawSpreadCurl(els, dir, SP_W, SP_H, fx, fy, startY, night) {
  const { front: dFront, backPlane: dBackPlane, underShadow: dUnderShadow, frontEdge: dFrontEdge, backShade: dBackShade } = els;
  const SPREAD_W = SP_W * 2;
  const clampedX = Math.max(0, Math.min(SPREAD_W, fx));

  if (dir === "next") {
    const u = (SPREAD_W - clampedX) / SPREAD_W;
    let px = clampedX - SP_W;
    const lift = Math.max(0, (startY - fy) * 0.65) + Math.sin(u * Math.PI) * 42;
    let py = SP_H - Math.max(6 * Math.min(1, u * 5), Math.min(SP_H * 0.42, lift));
    const dBot = Math.hypot(px, py - SP_H);
    if (dBot > SP_W - 0.5) { const k = (SP_W - 0.5) / dBot; px *= k; py = SP_H + (py - SP_H) * k; }
    const maxDiag = Math.hypot(SP_W, SP_H) - 1;
    const dTop = Math.hypot(px, py);
    if (dTop > maxDiag) { const k = maxDiag / dTop; px *= k; py *= k; }
    if (py > SP_H - 0.5) py = SP_H - 0.5;
    if (px > SP_W - 1.5) px = SP_W - 1.5;

    const vx = px - SP_W, vy = py - SP_H, len = Math.hypot(vx, vy);
    if (len < 1.5) {
      dFront.style.clipPath = "none"; dBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
      dUnderShadow.style.opacity = "0"; dFrontEdge.style.opacity = "0"; return u;
    }
    const nx = vx / len, ny = vy / len, mx = (SP_W + px) * 0.5, my = (SP_H + py) * 0.5;
    dFront.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, mx, my, nx, ny));
    dBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, SP_W - mx, my, nx, -ny));
    const r11 = 1 - 2 * nx * nx, r12 = -2 * nx * ny, r21 = r12, r22 = 1 - 2 * ny * ny;
    const dot = mx * nx + my * ny, rx = 2 * dot * nx, ry = 2 * dot * ny;
    dBackPlane.style.transform = `matrix(${(-r11).toFixed(6)},${(-r21).toFixed(6)},${r12.toFixed(6)},${r22.toFixed(6)},${(SP_W + r11 * SP_W + rx).toFixed(2)},${(r21 * SP_W + ry).toFixed(2)})`;

    const gmx = SP_W + mx, gmy = my;
    const angleDeg = Math.atan2(-ny, -nx) * 180 / Math.PI;
    const s = Math.sin(Math.max(0, Math.min(1, u)) * Math.PI);
    const castW = Math.round(36 + 38 * s);
    const underAlpha = (night ? 0.64 : 0.38) * Math.min(1, s * 1.45);
    dUnderShadow.style.opacity = "1";
    dUnderShadow.style.transform = `translate(${gmx.toFixed(1)}px,${gmy.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1100px)`;
    dUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "34,24,12"},${underAlpha.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "34,24,12"},${(underAlpha * 0.44).toFixed(3)}) ${Math.round(castW * 0.44)}px, transparent ${castW}px)`;

    const frontAlpha = (night ? 0.24 : 0.11) * s;
    dFrontEdge.style.opacity = "1";
    dFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1100px)`;
    dFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "44,32,16"},${frontAlpha.toFixed(3)}) 0px, transparent 18px)`;

    const bAngle = Math.atan2(-ny, nx) * 180 / Math.PI;
    const curlDepth = Math.max(30, Math.min(155, len * 0.44));
    dBackShade.style.transform = `translate(${(SP_W - mx).toFixed(1)}px,${my.toFixed(1)}px) rotate(${bAngle.toFixed(2)}deg) translate(0px,-1100px)`;
    dBackShade.style.background = !night
      ? `linear-gradient(90deg, rgba(46,34,18,${(0.24 * s + 0.04).toFixed(3)}) 0px, rgba(255,253,246,${(0.42 * s + 0.06).toFixed(3)}) ${Math.round(curlDepth * 0.26)}px, rgba(255,252,244,${(0.14 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(56,42,22,${(0.11 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`
      : `linear-gradient(90deg, rgba(0,0,0,${(0.42 * s + 0.06).toFixed(3)}) 0px, rgba(242,232,212,${(0.09 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(0,0,0,${(0.20 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`;
    return u;
  }

  const u = clampedX / SPREAD_W;
  let px = clampedX;
  const lift = Math.max(0, (startY - fy) * 0.65) + Math.sin(u * Math.PI) * 42;
  let py = SP_H - Math.max(6 * Math.min(1, u * 5), Math.min(SP_H * 0.42, lift));
  const dBot = Math.hypot(px - SP_W, py - SP_H);
  if (dBot > SP_W - 0.5) { const k = (SP_W - 0.5) / dBot; px = SP_W + (px - SP_W) * k; py = SP_H + (py - SP_H) * k; }
  const maxDiag = Math.hypot(SP_W, SP_H) - 1;
  const dTop = Math.hypot(px - SP_W, py);
  if (dTop > maxDiag) { const k = maxDiag / dTop; px = SP_W + (px - SP_W) * k; py *= k; }
  if (py > SP_H - 0.5) py = SP_H - 0.5;
  if (px < 1.5) px = 1.5;

  const vx = px, vy = py - SP_H, len = Math.hypot(vx, vy);
  if (len < 1.5) {
    dFront.style.clipPath = "none"; dBackPlane.style.clipPath = "polygon(0 0,0 0,0 0)";
    dUnderShadow.style.opacity = "0"; dFrontEdge.style.opacity = "0"; return u;
  }
  const nx = vx / len, ny = vy / len, mx = px * 0.5, my = (SP_H + py) * 0.5;
  dFront.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, mx, my, nx, ny));
  dBackPlane.style.clipPath = polyToCss(clipRectByHalfPlane(SP_W, SP_H, SP_W - mx, my, nx, -ny));
  const r11 = 1 - 2 * nx * nx, r12 = -2 * nx * ny, r21 = r12, r22 = 1 - 2 * ny * ny;
  const dot = mx * nx + my * ny, rx = 2 * dot * nx, ry = 2 * dot * ny;
  dBackPlane.style.transform = `matrix(${(-r11).toFixed(6)},${(-r21).toFixed(6)},${r12.toFixed(6)},${r22.toFixed(6)},${(r11 * SP_W + rx).toFixed(2)},${(r21 * SP_W + ry).toFixed(2)})`;

  const angleDeg = Math.atan2(-ny, -nx) * 180 / Math.PI;
  const s = Math.sin(Math.max(0, Math.min(1, u)) * Math.PI);
  const castW = Math.round(36 + 38 * s);
  const underAlpha = (night ? 0.64 : 0.38) * Math.min(1, s * 1.45);
  dUnderShadow.style.opacity = "1";
  dUnderShadow.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${angleDeg.toFixed(2)}deg) translate(0px,-1100px)`;
  dUnderShadow.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "34,24,12"},${underAlpha.toFixed(3)}) 0px, rgba(${night ? "0,0,0" : "34,24,12"},${(underAlpha * 0.44).toFixed(3)}) ${Math.round(castW * 0.44)}px, transparent ${castW}px)`;

  const frontAlpha = (night ? 0.24 : 0.11) * s;
  dFrontEdge.style.opacity = "1";
  dFrontEdge.style.transform = `translate(${mx.toFixed(1)}px,${my.toFixed(1)}px) rotate(${(angleDeg + 180).toFixed(2)}deg) translate(0px,-1100px)`;
  dFrontEdge.style.background = `linear-gradient(90deg, rgba(${night ? "0,0,0" : "44,32,16"},${frontAlpha.toFixed(3)}) 0px, transparent 18px)`;

  const bAngle = Math.atan2(-ny, nx) * 180 / Math.PI;
  const curlDepth = Math.max(30, Math.min(155, len * 0.44));
  dBackShade.style.transform = `translate(${(SP_W - mx).toFixed(1)}px,${my.toFixed(1)}px) rotate(${bAngle.toFixed(2)}deg) translate(0px,-1100px)`;
  dBackShade.style.background = !night
    ? `linear-gradient(90deg, rgba(46,34,18,${(0.24 * s + 0.04).toFixed(3)}) 0px, rgba(255,253,246,${(0.42 * s + 0.06).toFixed(3)}) ${Math.round(curlDepth * 0.26)}px, rgba(255,252,244,${(0.14 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(56,42,22,${(0.11 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`
    : `linear-gradient(90deg, rgba(0,0,0,${(0.42 * s + 0.06).toFixed(3)}) 0px, rgba(242,232,212,${(0.09 * s + 0.02).toFixed(3)}) ${Math.round(curlDepth * 0.28)}px, rgba(242,232,212,${(0.03 * s).toFixed(3)}) ${Math.round(curlDepth * 0.60)}px, rgba(0,0,0,${(0.20 * s).toFixed(3)}) ${Math.round(curlDepth)}px, transparent ${Math.round(curlDepth * 1.45)}px)`;
  return u;
}
