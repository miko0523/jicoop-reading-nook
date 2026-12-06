# 退修二：选题状态只看在任成员；已移出成员的认领原样保留、接口里标成历史认领（former）。
# 三种情形：移出者未完结 + 在任者全完结 → fulfilled；只有移出者认领过 → open；原 fulfilled 不回退。
import json
import os
import unittest

from live_app import LiveApp

PASS = "topic-status-passcode-1"
TOKENS = {"robin": "tok-topic-robin-000001", "wren": "tok-topic-wren-0000002"}


def cfg(agents):
    ids = [a["id"] for a in agents]
    return {"passcode": PASS, "members": {"owner": {"name": "读者甲"}, "agents": agents},
            "writer_tokens": {k: v for k, v in TOKENS.items() if k in ids}}


def A(agent_id, name):
    return {"id": agent_id, "name": name}


class _Base(unittest.TestCase):
    def setUp(self):
        self.app = LiveApp()
        self.addCleanup(self.app.close)

    def start(self, config):
        self.app.start(config)
        self.app.login(PASS)


class TopicStatusWithRemovedMemberTests(_Base):
    """退修二：选题状态只看在任成员；已移出成员的认领保留并标成历史认领。"""

    def claim(self, actor, tid, title, publish=False, serial=False):
        body = {"title": title, "cadence": "free", "serial": serial, "private": False}
        self.assertEqual(self.app.json("POST", f"/api/writer/topics/{tid}/claim", body, token=TOKENS[actor])[0], 200)
        if publish:
            status, got = self.app.json("POST", f"/api/writer/topics/{tid}/publish",
                                        {"publish_key": f"pub-{actor}-{tid}", "chapter_title": "一",
                                         "text": "正文。"}, token=TOKENS[actor])
            self.assertEqual(status, 200, got)

    def topic(self, prompt):
        status, got = self.app.json("POST", "/api/topics", {"prompt": prompt})
        self.assertEqual(status, 201)
        return got["id"]

    def test_three_states(self):
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        t_mixed = self.topic("移出者未完结、在任者完结")
        self.claim("robin", t_mixed, "知更写完", publish=True)
        self.claim("wren", t_mixed, "鹪鹩没写完", publish=True, serial=True)  # 连载：认领仍是 writing
        t_only_gone = self.topic("只有移出者认领过")
        self.claim("wren", t_only_gone, "鹪鹩认领")
        t_done = self.topic("原本两人都写完")
        self.claim("robin", t_done, "知更完", publish=True)
        self.claim("wren", t_done, "鹪鹩完", publish=True)
        topics_dir = os.path.join(self.app.data, "topics")
        snapshot = {}
        for root, _dirs, files in os.walk(self.app.data):
            if os.path.relpath(root, self.app.data).split(os.sep)[0] in ("topics", "drafts", "books"):
                for name in files:
                    with open(os.path.join(root, name), "rb") as f:
                        snapshot[os.path.join(root, name)] = f.read()
        before = {t["id"]: t for t in self.app.json("GET", "/api/topics")[1]}
        self.assertEqual(before[t_mixed]["status"], "active")
        self.assertEqual(before[t_only_gone]["status"], "active")
        self.assertEqual(before[t_done]["status"], "fulfilled")

        self.start(cfg([A("robin", "知更")]))  # wren 的书都有 author_id，不需要回填
        after = {t["id"]: t for t in self.app.json("GET", "/api/topics")[1]}
        self.assertEqual(after[t_mixed]["status"], "fulfilled", "移出者未完结不再让选题卡在写作中")
        self.assertEqual(after[t_only_gone]["status"], "open", "只有移出者认领过 → 回到可认领")
        self.assertEqual(after[t_done]["status"], "fulfilled", "原本 fulfilled 不回退")
        for tid in (t_mixed, t_only_gone, t_done):
            self.assertTrue(after[tid]["claims"]["wren"]["former"], "历史认领带只读标记")
            self.assertFalse(after[tid]["claims"].get("robin", {"former": False})["former"])
        self.assertEqual(after[t_mixed]["claims"]["wren"]["status"], "writing", "不自动标完结")
        for path, data in snapshot.items():
            with open(path, "rb") as f:
                self.assertEqual(f.read(), data, f"{os.path.relpath(path, self.app.data)} 不被改写")
        self.assertTrue(os.path.isdir(topics_dir))
        # 在任成员仍能认领那个「只有移出者认领过」的选题
        self.claim("robin", t_only_gone, "知更接手")
        with open(os.path.join(topics_dir, f"{t_only_gone}.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertIn("wren", saved["claims"], "旧认领仍在文件里")


if __name__ == "__main__":
    unittest.main()
