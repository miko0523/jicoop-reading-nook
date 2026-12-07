// 首帧外观（经典脚本，放在 <head> 最前面、所有样式表之前；CSP 是 script-src 'self'，所以不能内联）。
// 合包脚本跑起来之前页面会先按默认样式画一帧，纸书设置下就是一下白闪。这里在样式表生效前按本机设置
// 提前挂上 data-page-style / data-paper-theme（与 settings.js apply() 同口径，键名同 settings.js 的 KEY）；
// 直达阅读页时再挂 data-paper-boot（paper-loading.css 据此给纸书底色、藏默认顶栏），路由一接手 reader.js 就把它摘掉。
// 只读本机设置，不发任何请求。
(function () {
  "use strict";
  try {
    var st = JSON.parse(localStorage.getItem("nook_v2_settings") || "{}") || {};
    var ds = document.documentElement.dataset;
    if (st.pageStyle === "paper") {
      ds.pageStyle = "paper";
      ds.paperTheme = st.paperTheme === "night" ? "night" : "day";
      if (/^#\/read\//.test(location.hash)) ds.paperBoot = "1";
    }
  } catch (e) { /* 隐私模式读不到设置：照默认样式来 */ }
})();
