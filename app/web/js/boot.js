// 首帧主题（经典脚本，放在 <head> 最前面、所有样式表之前；CSP 是 script-src 'self'，所以不能内联）。
// 合包脚本跑起来之前页面会先按默认主题画一帧，夜间 / 纸书设置下就是一下白闪。这里在样式表生效前
// 按本机设置提前挂上 data-theme（四套主题，与 settings.js themeOf() 同一口径），
// 纸书再挂 data-page-style / data-paper-theme（与 settings.js apply() 同口径，键名同 settings.js 的 KEY）；
// 直达阅读页时再挂 data-paper-boot（paper-loading.css 据此给纸书底色、藏默认顶栏），路由一接手 reader.js 就把它摘掉。
// 默认 · 日间什么都不写（:root 本身就是这一套）。只读本机设置，不发任何请求。
(function () {
  "use strict";
  try {
    var st = JSON.parse(localStorage.getItem("nook_v2_settings") || "{}") || {};
    var ds = document.documentElement.dataset;
    if (st.pageStyle === "paper") {
      ds.pageStyle = "paper";
      ds.paperTheme = st.paperTheme === "night" ? "night" : "day";
      ds.theme = "paper-" + ds.paperTheme;
      if (/^#\/read\//.test(location.hash)) ds.paperBoot = "1";
    } else if (st.defaultTheme === "night") {
      ds.theme = "default-night";
    }
  } catch (e) { /* 隐私模式读不到设置：照默认主题来 */ }
})();
