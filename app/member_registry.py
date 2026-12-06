"""成员登记册：记下出现过的每个身份 id、用过的显示名、在任/已移出，跨重启对账。

文件：<data_dir>/member_registry.json（新增的元数据文件，不改任何历史数据）。格式：

    {
      "format": "reading-nook-member-registry/1",
      "agents": {
        "<成员 id>": {
          "status": "active" | "removed",
          "names": ["最早的名字", ..., "最近的名字"],      # 只增不减
          "events": [{"at": "YYYY-MM-DD HH:MM", "event": "init|added|renamed|removed|reinstated",
                      "name": "..."}]
        }
      },
      "owner": {
        "ids": ["当前或历史上用过的主人 id", ...],          # 只增不减
        "names": ["主人用过的显示名", ...],
        "events": [...]
      }
    }

它保证三件事（违反时 app.py 中文报错拒绝启动，登记册不写）：
1. id 不重分配：已移出的成员 id 再次出现在配置里，必须在 members.reinstated 里显式声明
   「是原来那位回来了」；主人用过的 id 不能给 AI 成员用，AI 成员用过的 id 也不能当主人 id；
   主人用过的 id 必须仍是当前 id 或在 legacy_ids 里（否则他的旧批注就认不出主人了）。
2. 回填先于改名/移除：这次启动要改名或移除的成员，如果数据里还有没写 author_id、
   按登记册能唯一推断成他的旧书，先拒绝启动，让人跑 tools/backfill_author_ids.py。
3. 第一次没有登记册时只按当前配置初始化——它只代表「从现在起见过的成员」，
   不据此推断更早的归属（初始化只记当前名字，不会让任何旧书多出一个可推断的名字）。
4. 归属不变量：没有 author_id 的旧书按显示名推断时，只认 init 时登记的身份和当时的名字
   （init_agent_names / owner_init_names）；之后新加入的成员、改出来的新名字、恢复时的新名字
   都不产生新的推断匹配，只参与判歧义。这类书只能经回填工具 --map 人工确认后才可写。

本模块只做计算（plan / blocking_books）和读写；什么时候提交由 app.py 决定：
全部配置校验与迁移检查都通过、服务成功监听之后才原子写入。读坏了一律报错，不当成空的重建。
"""
import copy
import json
import os
import time

import members

FILENAME = "member_registry.json"
FORMAT = "reading-nook-member-registry/1"
STATUSES = ("active", "removed")


class RegistryError(ValueError):
    """登记册损坏或本次配置与登记册冲突；消息是给人看的中文。"""


def path_for(data_dir):
    return os.path.join(data_dir, FILENAME)


def _check_names(value, where):
    if not isinstance(value, list) or not all(isinstance(n, str) and n for n in value):
        raise RegistryError(f"成员登记册损坏：{where}.names 必须是非空字符串数组")


def validate(reg):
    """结构校验；不合法抛 RegistryError（调用方拒绝启动，不会当成空的）。"""
    if not isinstance(reg, dict) or reg.get("format") != FORMAT:
        raise RegistryError("成员登记册损坏：format 不对")
    agents, owner = reg.get("agents"), reg.get("owner")
    if not isinstance(agents, dict) or not isinstance(owner, dict):
        raise RegistryError("成员登记册损坏：缺 agents / owner")
    for agent_id, entry in agents.items():
        where = f"agents.{agent_id}"
        if not isinstance(agent_id, str) or not members.ID_RE.fullmatch(agent_id):
            raise RegistryError(f"成员登记册损坏：{where} 不是合法 id")
        if not isinstance(entry, dict) or entry.get("status") not in STATUSES:
            raise RegistryError(f"成员登记册损坏：{where}.status 不对")
        _check_names(entry.get("names"), where)
        if not entry["names"] or not isinstance(entry.get("events"), list):
            raise RegistryError(f"成员登记册损坏：{where} 缺名字或事件")
    ids = owner.get("ids")
    if not isinstance(ids, list) or not ids or not all(
            isinstance(i, str) and members.ID_RE.fullmatch(i) for i in ids):
        raise RegistryError("成员登记册损坏：owner.ids 必须是非空的合法 id 数组")
    _check_names(owner.get("names"), "owner")
    if not isinstance(owner.get("events"), list):
        raise RegistryError("成员登记册损坏：owner.events 必须是数组")
    return reg


def load(path):
    """文件不存在 → None（首次启动）；存在但读不了/格式不对 → RegistryError。"""
    if not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        raise RegistryError(f"成员登记册 {path} 读不了或不是合法 JSON（{type(exc).__name__}）；"
                            "不会把它当成空的重建，请从备份恢复或人工修好") from None
    return validate(raw)


def save(path, reg):
    """原子写：同目录临时文件 → fsync → replace。"""
    validate(reg)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def agent_name_history(reg):
    """{成员 id: 用过的全部显示名}，含已移出的成员；推断旧书归属用。"""
    return {agent_id: tuple(entry["names"]) for agent_id, entry in (reg or {}).get("agents", {}).items()}


def owner_name_history(reg):
    return tuple((reg or {}).get("owner", {}).get("names", ()))


def _init_name(entry):
    for event in entry.get("events", ()):
        if isinstance(event, dict) and event.get("event") == "init" and isinstance(event.get("name"), str):
            return event["name"]
    return None


def init_agent_names(reg):
    """{成员 id: 登记册建立（init）时的名字}；之后才加入的成员不在里面。

    从 events 里的 init 事件取，不加新字段，所以 b43b67f 起写出的登记册原样可读。
    没有 init 事件的条目（之后加入的、或手工改过的文件）一律不给推断名——安全侧。
    """
    out = {}
    for agent_id, entry in (reg or {}).get("agents", {}).items():
        name = _init_name(entry)
        if name is not None:
            out[agent_id] = name
    return out


def owner_init_names(reg):
    name = _init_name((reg or {}).get("owner", {}))
    return (name,) if name is not None else ()


def _event(entry, kind, now, name=None):
    item = {"at": now, "event": kind}
    if name is not None:
        item["name"] = name
    entry["events"].append(item)


def _init(table, now):
    reg = {"format": FORMAT, "agents": {}, "owner": {
        "ids": list(table.owner_ids), "names": [table.owner["name"]], "events": []}}
    _event(reg["owner"], "init", now, table.owner["name"])
    for agent in table.agents:
        entry = {"status": "active", "names": [agent["name"]], "events": []}
        _event(entry, "init", now, agent["name"])
        reg["agents"][agent["id"]] = entry
    return reg


def plan(old, table, now=None):
    """登记册 + 当前成员表 → (新登记册, 变更)。纯计算，不写盘；冲突抛 RegistryError。

    变更：{"init": bool, "added": [id], "renamed": [(id, 旧名, 新名)], "removed": [id], "reinstated": [id]}
    """
    now = now or time.strftime("%Y-%m-%d %H:%M")
    changes = {"init": False, "added": [], "renamed": [], "removed": [], "reinstated": []}
    if old is None:
        changes["init"] = True
        return _init(table, now), changes
    reg = copy.deepcopy(old)
    agents, owner = reg["agents"], reg["owner"]
    config_ids = [agent["id"] for agent in table.agents]

    # 主人与成员的 id 互不借用
    for agent_id in config_ids:
        if agent_id in owner["ids"]:
            raise RegistryError(f"成员 id {agent_id} 在登记册里是主人用过的 id，不能分配给 AI 成员")
    for owner_id in table.owner_ids:
        if owner_id in agents:
            raise RegistryError(f"主人 id {owner_id} 在登记册里是 AI 成员用过的 id，不能当主人 id")
    for old_owner_id in owner["ids"]:
        if old_owner_id not in table.owner_ids:
            raise RegistryError(
                f"主人以前用过的 id {old_owner_id} 不在 members.owner.id / legacy_ids 里；"
                "去掉它会让旧批注认不出主人，请把它加进 members.owner.legacy_ids")
    for owner_id in table.owner_ids:
        if owner_id not in owner["ids"]:
            owner["ids"].append(owner_id)
            _event(owner, "owner_id_added", now, owner_id)
    if table.owner["name"] not in owner["names"]:
        owner["names"].append(table.owner["name"])
        _event(owner, "renamed", now, table.owner["name"])

    for agent in table.agents:
        agent_id, name = agent["id"], agent["name"]
        entry = agents.get(agent_id)
        if entry is None:
            if agent_id in table.reinstated:
                raise RegistryError(f"members.reinstated 里的 {agent_id} 在登记册里没有移出记录，不需要恢复")
            agents[agent_id] = {"status": "active", "names": [name], "events": []}
            _event(agents[agent_id], "added", now, name)
            changes["added"].append(agent_id)
            continue
        if entry["status"] == "removed":
            if agent_id not in table.reinstated:
                raise RegistryError(
                    f"成员 id {agent_id} 以前用过、已被移出（用过的名字：{'、'.join(entry['names'])}）。"
                    "id 不重新分配给新成员：新成员请换一个 id；如果确实是原来那位回来了，"
                    f"在 members.reinstated 里写上 \"{agent_id}\"")
            entry["status"] = "active"
            _event(entry, "reinstated", now, name)
            changes["reinstated"].append(agent_id)
        if entry["names"][-1] != name:
            changes["renamed"].append((agent_id, entry["names"][-1], name))
            if name in entry["names"]:
                entry["names"].remove(name)  # 改回用过的名字：挪到最后，表示「最近的名字」
            entry["names"].append(name)
            _event(entry, "renamed", now, name)
    for agent_id, entry in agents.items():
        if entry["status"] == "active" and agent_id not in config_ids:
            entry["status"] = "removed"
            _event(entry, "removed", now)
            changes["removed"].append(agent_id)
    return reg, changes


def _legacy_books(books_dir):
    """数据里没写 author_id 的 writing_nook 旧书：[(slug, meta)]。只读。"""
    out = []
    if not os.path.isdir(books_dir):
        return out
    for slug in sorted(os.listdir(books_dir)):
        path = os.path.join(books_dir, slug, "meta.json")
        if os.path.islink(os.path.join(books_dir, slug)) or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get("source") == "writing_nook" and "author_id" not in meta:
            out.append((slug, meta))
    return out


def blocking_books(old, changes, books_dir):
    """这次要改名/移除的成员名下、按旧登记册能唯一推断出来但还没回填 author_id 的旧书。

    返回 [(slug, 成员 id, 书上的显示名)]；非空时调用方应拒绝启动，先跑回填工具。
    首次初始化（old 为 None）不检查：登记册没见过的历史，无从判断，也不据此推断。
    """
    if old is None:
        return []
    affected = {agent_id for agent_id, _old, _new in changes["renamed"]} | set(changes["removed"])
    if not affected:
        return []
    history = agent_name_history(old)
    out = []
    for slug, meta in _legacy_books(books_dir):
        author, _how = members.resolve_author(meta, {}, None, history=history,
                                              owner_history=owner_name_history(old),
                                              init_names=init_agent_names(old),
                                              owner_init_names=owner_init_names(old))
        if author in affected:
            out.append((slug, author, meta.get("author")))
    return out
