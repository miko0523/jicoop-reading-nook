"""测试共用的成员表 fixture。

业务代码不写死任何成员；测试用的三位虚构 AI 成员（id 与展示名）在这里显式配置，
各测试写沙盒 config.json 时带上 TEST_MEMBERS。顺序就是通知对象的落盘顺序。
主人用缺省 id（owner）；现有测试数据里旧批注的 owner 值是历史 id，经 legacy_ids 承接。
"""
LEGACY_OWNER_ID = "prev-reader"
TEST_MEMBERS = {
    "owner": {"name": "阿读", "short": "读", "color": "#F4813B", "legacy_ids": [LEGACY_OWNER_ID]},
    "agents": [
        {"id": "alder", "name": "桤木", "short": "桤", "color": "#24483F"},
        {"id": "birch", "name": "白桦", "short": "桦", "color": "#4F7BC0"},
        {"id": "cedar", "name": "雪松", "short": "松", "color": "#D8BC6E", "due_reminders": True},
    ],
}
