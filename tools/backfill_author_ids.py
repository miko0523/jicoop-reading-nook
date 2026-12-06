#!/usr/bin/env python3
"""一次性回填：给没有 author_id 的旧书（meta.source == "writing_nook"）补上作者的成员 id。

为什么：书的归属以前只存显示名（meta.author），权限靠拿成员表的名字反查；成员一改名旧书就
认不出主人。现在归属以 meta.author_id（成员 id）为准，旧书在服务里按「显示名唯一匹配到当前
成员表某一位」临时推断，推断不出就拒绝修改。这个工具把能推断的旧书一次性写上 author_id，
之后改名就不受影响了。**最好在改成员显示名之前跑。**

规则（与服务里的 app.book_author 同一口径）：
- 只处理 source == "writing_nook" 且没有 author_id 字段的书；已有 author_id 的一律不动（幂等）；
- 自动推断只认登记册第一次建立（init）时就登记的成员和当时的名字（没有登记册时 = 当前配置，
  等同于服务首次启动时的初始化）；当前名字、之后改出来的名字、主人的名字只用来判歧义。
  meta.author 恰好只对应一个 init 身份、且没有别的身份用过这个名字 → 写入该 id；
- 名字只在登记册建立之后才出现（新加入的成员、改出来的新名字）的书单独列为「需人工确认」，
  不自动认，用 --map 指定；
- 对不上、对上多个身份（含与主人同名、同一个名字历史上属于过两个成员）、没有 author →
  列为「推断不出」，不写；可以用 --map "旧显示名=成员id" 手工指定（id 必须是配置或登记册里的成员）；
- --map 优先于自动推断；只加 author_id 一个键，其余内容原样保留；写入用同目录临时文件 + 原子替换。

服务启动时如果发现要改名/移除的成员名下还有没回填的旧书，会拒绝启动并提示跑这个工具。
因为工具读登记册里的历史名字，用改动前或改动后的那份配置跑都可以。

用法（默认 dry-run，只列出将写入什么，不改任何文件）：
    python3 tools/backfill_author_ids.py --config app/config.json
    python3 tools/backfill_author_ids.py --config app/config.json --apply
    python3 tools/backfill_author_ids.py --config app/config.json --map "旧笔名=robin" [--apply]
可用 --data-dir 覆盖配置里的 data_dir。运行时请先停服务，避免和服务同时写 meta.json。
"""
import argparse
import json
import os
import sys

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")


def _load_app_modules():
    # 按文件路径加载纯模块 members.py / member_registry.py，不 import app（app 会读 config 并做启动检查）
    sys.path.insert(0, APP_DIR)  # member_registry 里 import members，要能找到同一份
    import member_registry
    import members

    return members, member_registry


def plan(data_dir, table, members_mod, history=None, owner_history=(), mapping=None,
         init_names=None, owner_init_names=()):
    """扫描书目录，返回 (将写入 [(slug, id, 显示名, 依据)], 推断不出 [(slug, 原因, 显示名)], 已有 id 的本数)。"""
    books_dir = os.path.join(data_dir, "books")
    writes, unresolved, already = [], [], 0
    if not os.path.isdir(books_dir):
        return writes, unresolved, already
    for slug in sorted(os.listdir(books_dir)):
        meta_path = os.path.join(books_dir, slug, "meta.json")
        if os.path.islink(os.path.join(books_dir, slug)) or not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, json.JSONDecodeError):
            unresolved.append((slug, "meta.json 读不了", None))
            continue
        if not isinstance(meta, dict) or meta.get("source") != "writing_nook":
            continue
        if "author_id" in meta:
            already += 1
            continue
        name = meta.get("author")
        if mapping and name in mapping:
            writes.append((slug, mapping[name], name, "手工映射"))
            continue
        author, how = members_mod.resolve_author(meta, table.names, table.owner["name"],
                                                 history=history, owner_history=owner_history,
                                                 init_names=init_names, owner_init_names=owner_init_names)
        if author is None:
            unresolved.append((slug, how, name))
        else:
            writes.append((slug, author, name, "按名字推断"))
    return writes, unresolved, already


def apply_one(data_dir, slug, author_id):
    """给一本书写 author_id：重读、只加一个键、原子替换；期间已被写上则跳过。返回是否真写了。"""
    meta_path = os.path.join(data_dir, "books", slug, "meta.json")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    if "author_id" in meta:
        return False
    meta["author_id"] = author_id
    tmp = meta_path + ".backfill.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)  # 与服务的 save_json 同格式
    os.replace(tmp, meta_path)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="给旧书补 meta.author_id（默认 dry-run）")
    parser.add_argument("--config", default=os.path.join(APP_DIR, "config.json"), help="config.json 路径")
    parser.add_argument("--data-dir", help="数据目录（缺省取配置里的 data_dir，再缺省取 app 目录）")
    parser.add_argument("--apply", action="store_true", help="真的写入；不加只列出计划")
    parser.add_argument("--map", action="append", default=[], metavar="旧显示名=成员id",
                        help="手工指定：作者显示名等于「旧显示名」的旧书归给该成员 id（可重复）")
    args = parser.parse_args(argv)

    members_mod, registry_mod = _load_app_modules()
    try:
        with open(args.config, encoding="utf-8") as f:
            cfg = json.load(f)
        table = members_mod.parse(cfg.get("members"), legacy_owner_name=cfg.get("user_name"))
    except (OSError, json.JSONDecodeError, members_mod.MembersConfigError) as exc:
        print(f"读不了配置或成员表不合法：{exc}", file=sys.stderr)
        return 2
    data_dir = args.data_dir or cfg.get("data_dir") or os.path.dirname(os.path.abspath(args.config))
    try:
        registry = registry_mod.load(registry_mod.path_for(data_dir))
    except registry_mod.RegistryError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    history = registry_mod.agent_name_history(registry)
    known = set(table.names) | set(history)
    mapping = {}
    for item in args.map:
        name, sep, agent_id = item.rpartition("=")
        name, agent_id = name.strip(), agent_id.strip()
        if not sep or not name or agent_id not in known:
            print(f"--map {item!r} 不对：要写成「旧显示名=成员id」，且 id 必须是配置或登记册里的成员"
                  f"（现有：{'、'.join(sorted(known)) or '无'}）", file=sys.stderr)
            return 2
        if mapping.get(name, agent_id) != agent_id:
            print(f"--map 里「{name}」对应了两个不同的 id", file=sys.stderr)
            return 2
        mapping[name] = agent_id

    if registry is None:
        # 还没有登记册：等同于服务第一次启动时的初始化——只认当前配置里的成员和名字
        init_names = dict(table.names)
        owner_init = (table.owner["name"],)
    else:
        init_names = registry_mod.init_agent_names(registry)
        owner_init = registry_mod.owner_init_names(registry)
    writes, unresolved, already = plan(data_dir, table, members_mod, history,
                                       registry_mod.owner_name_history(registry), mapping,
                                       init_names, owner_init)
    mode = "写入" if args.apply else "dry-run（不改文件，加 --apply 才写）"
    print(f"数据目录：{data_dir}　模式：{mode}")
    print(f"已有 author_id：{already} 本；可补：{len(writes)} 本；推断不出：{len(unresolved)} 本")
    written = 0
    if registry is None:
        print("（数据目录里还没有成员登记册：只按当前配置的名字推断）")
    for slug, author_id, name, how in writes:
        done = apply_one(data_dir, slug, author_id) if args.apply else False
        written += done
        verb = "已写入" if done else ("已存在，跳过" if args.apply else "将写入")
        print(f"  {verb}  {slug}  author_id={author_id}（显示名 {name}，{how}）")
    later = [item for item in unresolved if item[1] == "later_name"]
    for slug, how, name in unresolved:
        if how != "later_name":
            print(f"  推断不出  {slug}  原因={how}  显示名={name!r}（不写；该书在服务里拒绝修改，读不受影响）")
    if later:
        print(f"名字是登记册建立之后才出现的（{len(later)} 本）：不自动认作者，确认归属后用 --map \"显示名=成员id\" 指定：")
        for slug, _how, name in later:
            print(f"  需人工确认  {slug}  显示名={name!r}")
    if args.apply:
        print(f"本次写入 {written} 本。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
