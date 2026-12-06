// One source of truth for the local /v2/ app and the public /reader/ mount.
const readerMount = location.pathname.startsWith("/reader/");
export const APP_BASE = readerMount ? "/reader" : "/v2";
export const API_BASE = readerMount ? `${APP_BASE}/api` : "/api";

export function assetURL(path) {
  return `${APP_BASE}/${String(path).replace(/^\/+/, "")}`;
}

export function apiURL(path) {
  return `${API_BASE}/${String(path).replace(/^\/+/, "")}`;
}

// CSRF：只有后端在 /api/members 的 auth 段下发了 cookie/头名（反向代理断言模式、网关自己做 CSRF）时才带；
// 缺省口令模式靠 SameSite=Strict 会话 + 服务端 Origin 校验，不需要额外的头。
const CSRF = { cookie: "", header: "" };
const COOKIE_NAME_RE = /^[A-Za-z0-9_-]{1,64}$/;
const HEADER_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9-]{0,63}$/;

export function configureAuth(auth) {
  const cookie = auth && typeof auth.csrf_cookie === "string" ? auth.csrf_cookie : "";
  const header = auth && typeof auth.csrf_header === "string" ? auth.csrf_header : "";
  const ok = COOKIE_NAME_RE.test(cookie) && HEADER_NAME_RE.test(header);
  CSRF.cookie = ok ? cookie : "";
  CSRF.header = ok ? header : "";
}

function csrfToken() {
  if (!CSRF.cookie || typeof document === "undefined") return "";
  const prefix = `${CSRF.cookie}=`;
  const entry = document.cookie.split(";").map((item) => item.trim())
    .find((item) => item.startsWith(prefix));
  return entry ? decodeURIComponent(entry.slice(prefix.length)) : "";
}

export function apiFetch(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  if (CSRF.header && !["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = csrfToken();
    if (csrf) headers.set(CSRF.header, csrf);
  }
  return fetch(apiURL(path), { ...options, method, headers, credentials: "same-origin" });
}
