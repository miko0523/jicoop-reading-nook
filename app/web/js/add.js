// 添书（视觉第二版）：原「选题」「上传」两页合成一页——左「请他们写」（topics.js）、右「自己传」（upload.js），手机上下排。
// 旧地址照旧能用：#/topics 落到这一页并定位到「请他们写」，#/upload 定位到「自己传」；#/add 是顶栏入口。
import { topicsCardHtml, mountTopics } from "./topics.js?v=v1";
import { uploadCardHtml, mountUpload } from "./upload.js?v=v1";

/** focus："topics" | "upload" | null（从顶栏进来，停在页顶） */
export async function renderAdd(root, focus = null) {
  root.innerHTML = `
    <div class="page-wide add-page">
      <div class="page-head"><div><h1>添书</h1>
        <div class="sub">给书架添一本书：丢颗种子请他们写，或者自己传一本。</div></div></div>
      <div class="add-grid">${topicsCardHtml()}${uploadCardHtml()}</div>
    </div>`;
  const topics = root.querySelector("#add-topics");
  const upload = root.querySelector("#add-upload");
  const target = focus === "topics" ? topics : focus === "upload" ? upload : null;
  // 电脑两块并排都在首屏，定位只在手机（上下排）上真的会滚；scroll-margin-top 让开吸顶的顶栏
  const settle = () => { if (target && target.isConnected) target.scrollIntoView({ block: "start" }); };
  settle();
  // 选题列表读回来、上传探完权限，块的位置和页面高度都会变：两边都就位后再对一次位置
  await Promise.all([mountTopics(topics), mountUpload(upload)]);
  settle();
}
