"""成员表：主人（人类读者）+ 若干位 AI 成员，全部由 config.json 的 members 段决定。

代码里不写死任何成员 id 或名字；后端的 actor 白名单、展示名、前端的人名/人色/图例/
通知对象都从这里派生。配置格式（字段说明见 config.example.json）：

    "members": {
      "owner": {"id": "owner", "name": "我", "short": "我", "color": "#F4813B",
                "legacy_ids": ["old-owner-id"]},
      "agents": [
        {"id": "claude", "name": "Claude", "short": "C", "color": "#1B3A6B"},
        {"id": "gpt", "name": "GPT", "color": "#2F5D50", "due_reminders": true}
      ]
    }

- id：小写字母/数字/下划线/短横线，1–32 位，字母或数字开头；落盘里的 actor 就是它。
  family / user / owner 是接口里的保留字，不能当 AI 成员的 id。
- owner.id：主人的稳定内部 id，可省，缺省 "owner"；新写的批注 owner 字段就是它。
  不能是 family / user，也不能和任何 AI 成员 id 相同。
- owner.legacy_ids：可省，历史上用过的主人 id 列表。落盘旧批注里 owner 等于其中之一的，
  读取时一律视为主人（等价识别，不改写旧文件）；新写入只用 owner.id。
- name：展示名，书架上显示的作者名取它（改名立即生效）。书的归属按 meta.author_id（成员 id）判断；
  没有 author_id 的旧书才按 meta.author 显示名反查，所以成员之间仍不能重名。
- short：头像里的一个字，可省，缺省取 name 的第一个字。
- color：#RGB 或 #RRGGBB，可省，缺省按顺序取内置色板；下发时统一成小写 #rrggbb。
- reinstated：可省，成员 id 数组。一个 id 被移出配置后，登记册（member_registry.py）不许它再被
  分配出去；确实是原来那位回来了，就在这里写上它的 id，启动时登记册记一笔「恢复」。
- due_reminders：可省，true 表示该成员的连载到期时出现在 /api/notifier/reminders 里
  （给没有自己定时器、要靠通知链提醒的成员用）。不下发给前端。

成员表是公开信息；bearer token 仍在 writer_tokens 里单独配置，绝不进 public_dict()。
"""
import re

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
RESERVED_IDS = frozenset({"family", "user", "owner"})
MAX_AGENTS = 16
NAME_MAX = 40
SHORT_MAX = 4
DEFAULT_OWNER_COLOR = "#f4813b"
DEFAULT_AGENT_COLORS = (
    "#1b3a6b", "#2f5d50", "#8c6bb1", "#b5543c", "#3c7a89", "#a27b2c", "#5b6b2f", "#7a3e5c",
)
_AGENT_KEYS = frozenset({"id", "name", "short", "color", "due_reminders"})
_OWNER_KEYS = frozenset({"id", "name", "short", "color", "legacy_ids"})
DEFAULT_OWNER_ID = "owner"
OWNER_FORBIDDEN_IDS = frozenset({"family", "user"})  # 主人 id 可以是 owner，但不能撞接口保留字
MAX_LEGACY_IDS = 8


class MembersConfigError(ValueError):
    """成员表配置不合法；消息是给人看的中文，app.py 打印后拒绝启动。"""


def _name(value, where):
    if not isinstance(value, str) or not value.strip():
        raise MembersConfigError(f"{where}.name 必须是非空字符串")
    value = value.strip()
    if len(value) > NAME_MAX:
        raise MembersConfigError(f"{where}.name 不能超过 {NAME_MAX} 个字")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise MembersConfigError(f"{where}.name 不能含控制字符")
    return value


def _short(value, name, where):
    if value is None:
        return name[0]
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > SHORT_MAX:
        raise MembersConfigError(f"{where}.short 必须是 1–{SHORT_MAX} 个字的字符串")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise MembersConfigError(f"{where}.short 不能含控制字符")
    return value.strip()


def _color(value, default, where):
    if value is None:
        return default
    if not isinstance(value, str) or not COLOR_RE.fullmatch(value):
        raise MembersConfigError(f"{where}.color 必须是 #RGB 或 #RRGGBB 形式的颜色")
    raw = value[1:].lower()
    if len(raw) == 3:  # 统一成 #rrggbb：前端的透明度换算只认六位
        raw = "".join(ch * 2 for ch in raw)
    return "#" + raw


def _check_keys(entry, allowed, where):
    if "token" in entry:
        raise MembersConfigError(f"{where} 里不能写 token：成员表是公开的，token 放 writer_tokens")
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise MembersConfigError(f"{where} 有不认识的字段：{', '.join(unknown)}")


class Members:
    """解析后的成员表（只读）。agents 保持配置里的顺序，这也是通知对象落盘的顺序。"""

    def __init__(self, owner, agents, owner_id=DEFAULT_OWNER_ID, legacy_owner_ids=(), reinstated=()):
        self.owner = owner
        self.agents = agents
        self.owner_id = owner_id
        self.legacy_owner_ids = tuple(legacy_owner_ids)
        self.reinstated = tuple(reinstated)  # 显式声明「原来那位回来了」的成员 id（见 member_registry）

    @property
    def owner_ids(self):
        """当前主人 id 在前，历史 id 在后；判断「这条记录是不是主人写的」都用它。"""
        return (self.owner_id, *self.legacy_owner_ids)

    def is_owner_id(self, value):
        """落盘里的 owner 值是不是主人（当前 id 或任一历史 id）。非字符串一律不是。"""
        return isinstance(value, str) and value in self.owner_ids

    @property
    def names(self):
        """id → 展示名（按配置顺序），即旧代码里的 WRITER_NAMES。"""
        return {agent["id"]: agent["name"] for agent in self.agents}

    @property
    def reminder_ids(self):
        return tuple(agent["id"] for agent in self.agents if agent["due_reminders"])

    def public_dict(self):
        """给前端/匿名访问者的形状：只挑白名单字段，绝不带 token 或内部开关。"""
        # owner.ids：前端据此判断哪些批注是主人的（旧批注 owner 可能是历史 id，这些值本来就在
        # 公开的批注数据里，不是新暴露的信息）
        return {
            "owner": {"id": self.owner_id, "ids": list(self.owner_ids),
                      **{key: self.owner[key] for key in ("name", "short", "color")}},
            "agents": [
                {key: agent[key] for key in ("id", "name", "short", "color")}
                for agent in self.agents
            ],
        }


def parse(raw, legacy_owner_name=None):
    """config.json 的 members 段 → Members；不合法抛 MembersConfigError。

    缺 members 段时成员表为空（只能当纯阅读站用，不接任何 AI），主人显示名回落到
    旧键 user_name（legacy_owner_name），再回落到「我」。
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise MembersConfigError("members 必须是对象")
    _check_keys(raw, {"owner", "agents", "reinstated"}, "members")

    owner_raw = raw.get("owner", {})
    if not isinstance(owner_raw, dict):
        raise MembersConfigError("members.owner 必须是对象")
    _check_keys(owner_raw, _OWNER_KEYS, "members.owner")
    fallback = legacy_owner_name if isinstance(legacy_owner_name, str) and legacy_owner_name.strip() else "我"
    owner_name = _name(owner_raw.get("name", fallback), "members.owner")
    owner = {
        "name": owner_name,
        "short": _short(owner_raw.get("short"), owner_name, "members.owner"),
        "color": _color(owner_raw.get("color"), DEFAULT_OWNER_COLOR, "members.owner"),
    }

    agents_raw = raw.get("agents", [])
    if not isinstance(agents_raw, list):
        raise MembersConfigError("members.agents 必须是数组")
    if len(agents_raw) > MAX_AGENTS:
        raise MembersConfigError(f"members.agents 最多 {MAX_AGENTS} 位成员")
    agents, seen_ids, seen_names = [], set(), set()
    for i, entry in enumerate(agents_raw):
        where = f"members.agents[{i}]"
        if not isinstance(entry, dict):
            raise MembersConfigError(f"{where} 必须是对象")
        _check_keys(entry, _AGENT_KEYS, where)
        agent_id = entry.get("id")
        if not isinstance(agent_id, str) or not ID_RE.fullmatch(agent_id):
            raise MembersConfigError(
                f"{where}.id 只能用小写字母、数字、下划线、短横线，1–32 位且以字母或数字开头")
        if agent_id in RESERVED_IDS:
            raise MembersConfigError(f"{where}.id 不能用保留字 {agent_id}")
        if agent_id in seen_ids:
            raise MembersConfigError(f"{where}.id 重复：{agent_id}")
        name = _name(entry.get("name"), where)
        if name in seen_names:
            # 没有 author_id 的旧书按 meta.author 显示名反查作者，要求展示名唯一
            raise MembersConfigError(f"{where}.name 与其他成员重名：{name}")
        reminders = entry.get("due_reminders", False)
        if not isinstance(reminders, bool):
            raise MembersConfigError(f"{where}.due_reminders 必须是 true/false")
        seen_ids.add(agent_id)
        seen_names.add(name)
        agents.append({
            "id": agent_id,
            "name": name,
            "short": _short(entry.get("short"), name, where),
            "color": _color(entry.get("color"), DEFAULT_AGENT_COLORS[i % len(DEFAULT_AGENT_COLORS)], where),
            "due_reminders": reminders,
        })
    owner_id, legacy_ids = _owner_ids(owner_raw, seen_ids)
    reinstated = raw.get("reinstated", [])
    if not isinstance(reinstated, list) or any(
            not isinstance(item, str) or item not in seen_ids for item in reinstated):
        raise MembersConfigError(
            "members.reinstated 必须是数组，且每一项都是 members.agents 里现有的成员 id")
    if len(set(reinstated)) != len(reinstated):
        raise MembersConfigError("members.reinstated 有重复的 id")
    return Members(owner, agents, owner_id, legacy_ids, reinstated)


def _owner_ids(owner_raw, agent_ids):
    """members.owner.id / legacy_ids → (当前 id, 历史 id 元组)；不合法抛 MembersConfigError。"""
    owner_id = owner_raw.get("id", DEFAULT_OWNER_ID)
    if not isinstance(owner_id, str) or not ID_RE.fullmatch(owner_id):
        raise MembersConfigError(
            "members.owner.id 只能用小写字母、数字、下划线、短横线，1–32 位且以字母或数字开头")
    if owner_id in OWNER_FORBIDDEN_IDS:
        raise MembersConfigError(f"members.owner.id 不能用保留字 {owner_id}")
    if owner_id in agent_ids:
        raise MembersConfigError(f"members.owner.id 与 AI 成员 id 重复：{owner_id}")
    legacy = owner_raw.get("legacy_ids", [])
    if not isinstance(legacy, list) or len(legacy) > MAX_LEGACY_IDS:
        raise MembersConfigError(f"members.owner.legacy_ids 必须是数组，最多 {MAX_LEGACY_IDS} 个")
    seen = {owner_id}
    out = []
    for i, value in enumerate(legacy):
        where = f"members.owner.legacy_ids[{i}]"
        if not isinstance(value, str) or not ID_RE.fullmatch(value):
            raise MembersConfigError(f"{where} 只能用小写字母、数字、下划线、短横线，1–32 位")
        if value in OWNER_FORBIDDEN_IDS:
            raise MembersConfigError(f"{where} 不能用保留字 {value}")
        if value in agent_ids:
            # 历史主人 id 撞上 AI 成员 id：同一个落盘值没法判断是谁写的
            raise MembersConfigError(f"{where} 与 AI 成员 id 重复：{value}")
        if value in seen:
            raise MembersConfigError(f"{where} 重复：{value}")
        seen.add(value)
        out.append(value)
    return owner_id, tuple(out)


class AuthorUnresolved(PermissionError):
    """书的作者归属确定不了（没有 author_id、按显示名又对不上唯一一位）：拒绝修改，读不受影响。"""

    MESSAGE = ("这本书没有记录作者 id，按显示名也无法唯一对应到现有成员，暂不允许修改；"
               "请先运行 tools/backfill_author_ids.py 补上作者 id")


def resolve_author(meta, agent_names, owner_name=None, history=None, owner_history=(),
                   init_names=None, owner_init_names=()):
    """书的 meta → (作者成员 id 或 None, 依据)。

    依据：
    - "id"：meta.author_id 是合法 id，直接用（成员改名不受影响；已移出成员表的 id 也原样返回，
      调用方拿它和请求者比，移出的成员没有 token，自然改不了）；
    - "name"：没有 author_id 的旧书，meta.author 恰好只对应一个成员 id；
    - "bad_id"：author_id 存在但不是合法 id（不回落到按名字猜）；
    - "ambiguous"：这个名字对应到多于一个身份；
    - "later_name"：这个名字只是登记册建立之后才出现的（新加入的成员、之后改出来的名字、恢复时
      带的新名字）——不自动认，只能用回填工具 --map 人工确认；
    - "unmatched"：显示名谁也对不上（登记册没见过的旧名、只对上主人等）；
    - "missing"：两样都没有。

    名字 → 身份的候选：agent_names（当前 {id: 展示名}，即 WRITER_NAMES）+ history（成员登记册里
    每个 id 用过的全部显示名，含已移出的成员）+ 主人的当前名与历史名（owner_name / owner_history）。
    同一个名字只要曾属于两个以上不同身份（包括主人），一律算 ambiguous——不为了让书可写而猜作者。
    主人单独命中按 "unmatched" 处理（主人不经机器口写书，推断成主人也没有意义）。

    归属不变量（init_names 给出时）：能「推断成某人」的只有登记册第一次建立（init）时就登记的身份
    及其当时的名字（init_names = {id: init 时的名字}，主人的 init 名在 owner_init_names）。
    之后才出现的名字只参与「判歧义」，不产生新的匹配——原本推断不出的旧书，不会仅因为成员表
    变化（新加一位同名成员、有人改成这个名字）就自动归到某人名下。init_names=None 时不做这层限制。
    """
    if not isinstance(meta, dict):
        return None, "missing"
    if "author_id" in meta:
        value = meta.get("author_id")
        if isinstance(value, str) and ID_RE.fullmatch(value):
            return value, "id"
        return None, "bad_id"
    display = meta.get("author")
    if not isinstance(display, str) or not display:
        return None, "missing"
    owner_mark = object()
    # holders：凡是现在或曾经用过这个名字的身份（判歧义用）
    holders = {actor for actor, name in agent_names.items() if name == display}
    for actor, names in (history or {}).items():
        if display in names:
            holders.add(actor)
    if display == owner_name or display in owner_history:
        holders.add(owner_mark)
    # matches：能据此推断成作者的身份（有 init 限制时只认 init 名）
    if init_names is None:
        matches = set(holders)
    else:
        matches = {actor for actor, name in init_names.items() if name == display}
        if display in owner_init_names:
            matches.add(owner_mark)
    if len(holders | matches) > 1:
        return None, "ambiguous"
    if not matches:
        later = any(item is not owner_mark for item in holders)
        return None, "later_name" if later else "unmatched"
    if owner_mark in matches:
        return None, "unmatched"
    return matches.pop(), "name"


def check_writer_tokens(raw, members):
    """writer_tokens 校验：键必须是成员表里的 id，值必须是字符串；空串表示该成员暂不开机器口。

    返回 {id: token}（只含非空 token）。不合法抛 MembersConfigError。
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise MembersConfigError("writer_tokens 必须是对象（成员 id → bearer token）")
    known = set(members.names)
    out = {}
    for actor, token in raw.items():
        if actor not in known:
            raise MembersConfigError(
                f"writer_tokens 里的 {actor!r} 不在成员表里；请先在 members.agents 里登记这个 id")
        if not isinstance(token, str):
            raise MembersConfigError(f"writer_tokens 里 {actor} 的 token 必须是字符串")
        if token:
            out[actor] = token
    if len(set(out.values())) != len(out):
        raise MembersConfigError("writer_tokens 里有两位成员用了同一个 token，无法区分身份")
    return out
