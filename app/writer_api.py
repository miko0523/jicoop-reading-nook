"""写书/机器接口的路由分发（2026-10-01 口径：app.py 只留注册行，分发按职责移出）。

持有 /api/writer/*（选题、自主开书、claim/draft/publish）与 /api/agent/*（机器读口、
批注回复）的 match+dispatch；的 revise 与 的 media 各在自己模块里分发，
本模块不管。业务函数仍在 app.py，本模块只做路由转发与错误码映射，行为与内联期一致。
插章（/api/writer/books/<slug>/chapters/insert）的路由在 dispatch_post 末尾。
10/2 起 app.py 的 do_POST 登录之后先调 dispatch_post：自主开书、选题 claim/draft/publish、机器回复批注、
插章都只走这里（app.py 里逐行同款的内联副本已删）；revise / media 仍在 app.py 内联。
"""
import json
import re

import annotation_events
import annotations
import book_notes
import chapter_insert
import chapter_revision
import members

import app


def dispatch_get(handler, path, qs):
    """do_GET 的机器读口分发；命中返回 True，不命中返回 False 交回主分发。"""
    # 通知链读口：只认 notifier bearer，不认网页会话，也不受公网闸影响
    if path == "/api/notifier/annotation-events":
        if not handler._notifier_authed():
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        try:
            handler.send_json(annotation_events.read_events(after=qs.get("after")))
        except LookupError:
            handler.send_json({"error": "cursor_not_found"}, 409)
        return True
    if path == "/api/notifier/events":
        if not handler._notifier_authed():
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        handler.send_json([e for e in events if isinstance(e, dict)
                           and e.get("kind") == "topic_created"])
        return True
    # 10/1 拆分时漏搬：通知通道每拍先拉 events 再拉 reminders，这条 404 会让整拍抛错、选题通知也发不出去
    if path == "/api/notifier/reminders":
        if not handler._notifier_authed():
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        handler.send_json(app.due_reminders())
        return True
    actor = handler._writer_actor()
    if path == "/api/agent/books":
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
        else:
            handler.send_json(app.list_books())
        return True
    if path == "/api/agent/annotations/pending":
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
        else:
            handler.send_json(annotations.pending_annotations(actor))
        return True
    if path == "/api/agent/summary":
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
        else:
            handler.send_json(app.agent_summary(actor))
        return True
    m = re.match(r"^/api/agent/books/([^/]+)/chapters/(\d+)$", path)
    if m:
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        chapter = app.get_chapter(m.group(1), int(m.group(2)))
        handler.send_json(chapter) if chapter else handler.send_json({"error": "not found"}, 404)
        return True
    m = re.match(r"^/api/agent/books/([^/]+)/notes$", path)
    if m:
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        upto = qs.get("upto")
        if upto is not None and not upto.isdigit():
            handler.send_json({"error": "bad upto"}, 400)
            return True
        notes = book_notes.list_notes(m.group(1), None if upto is None else int(upto))
        handler.send_json(notes) if notes else handler.send_json({"error": "not found"}, 404)
        return True
    if path == "/api/writer/topics":
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
        else:
            handler.send_json(app.writer_topics(actor))
        return True
    if path == "/api/writer/status":
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
        else:
            handler.send_json(app.writer_status(actor))
        return True
    if path == "/api/writer/events":
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
        else:
            handler.send_json(app.load_json(app.WRITING_EVENTS_FILE, []))
        return True
    m = re.match(r"^/api/writer/topics/([a-f0-9]{12})/draft$", path)
    if m:
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        draft = app.load_draft(m.group(1), actor)
        handler.send_json(draft) if draft else handler.send_json({"error": "not found"}, 404)
        return True
    return False


def dispatch_post(handler, path):
    """do_POST 的写书/机器回复分发；命中返回 True，不命中返回 False 交回主分发。"""
    if path == "/api/writer/books":
        actor = handler._writer_actor()
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        try:
            data = json.loads(handler.body() or b"{}")
            result = app.create_writer_topic(actor, data)
            handler.send_json(result, 200 if result.get("replayed") else 201)
        except app.PayloadTooLarge:
            handler.send_json({"error": "payload too large"}, 413)
        except (app.BadRequest, json.JSONDecodeError, ValueError, TypeError):
            handler.send_json({"error": "bad request"}, 400)
        except PermissionError:
            handler.send_json({"error": "idempotency conflict"}, 409)
        return True

    writer_match = re.match(r"^/api/writer/topics/([a-f0-9]{12})/(claim|draft|publish)$", path)
    if writer_match:
        actor = handler._writer_actor()
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        try:
            data = json.loads(handler.body() or b"{}")
            topic_id, action = writer_match.groups()
            if action == "claim":
                handler.send_json(app.claim_topic(topic_id, actor, data))
            elif action == "draft":
                handler.send_json(app.save_topic_draft(topic_id, actor, data))
            else:
                handler.send_json(app.publish_topic_chapter(topic_id, actor, data))
        except app.PayloadTooLarge:
            handler.send_json({"error": "payload too large"}, 413)
        except (app.BadRequest, json.JSONDecodeError, ValueError, TypeError):
            handler.send_json({"error": "bad request"}, 400)
        except LookupError:
            handler.send_json({"error": "not found"}, 404)
        except members.AuthorUnresolved as exc:
            handler.send_json(app.forbidden_body(exc), 403)
        except PermissionError:
            handler.send_json({"error": "already claimed"}, 409)
        return True

    reply_match = re.match(
        r"^/api/agent/annotations/([^/]+)/(\d+)/([a-f0-9]{8})/reply$", path
    )
    if reply_match:
        actor = handler._writer_actor()
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        try:
            data = json.loads(handler.body() or b"{}")
            slug, chapter, annotation_id = reply_match.groups()
            handler.send_json(
                annotations.reply_annotation(actor, slug, int(chapter), annotation_id,
                                             data.get("text"))
            )
        except app.PayloadTooLarge:
            handler.send_json({"error": "payload too large"}, 413)
        except (app.BadRequest, json.JSONDecodeError, ValueError, TypeError):
            handler.send_json({"error": "bad request"}, 400)
        except LookupError:
            handler.send_json({"error": "not found"}, 404)
        except PermissionError:
            # 条目点名了别人：未被点名的 actor 不能经机器入口回复
            handler.send_json({"error": "forbidden"}, 403)
        return True

    insert_match = re.match(r"^/api/writer/books/([^/]+)/chapters/insert$", path)
    if insert_match:
        # 作者在自己书的已上架章节中间插一章；事务在 chapter_insert，这里只转发+映射错误码
        actor = handler._writer_actor()
        if not actor:
            handler.send_json({"error": "unauthorized"}, 401)
            return True
        try:
            data = json.loads(handler.body() or b"{}")
            handler.send_json(chapter_insert.insert_chapter(insert_match.group(1), actor, data))
        except app.PayloadTooLarge:
            handler.send_json({"error": "payload too large"}, 413)
        except (app.BadRequest, json.JSONDecodeError, ValueError, TypeError):
            handler.send_json({"error": "bad request"}, 400)
        except LookupError:
            handler.send_json({"error": "not found"}, 404)
        except chapter_revision.KeyConflict:
            handler.send_json({"error": "key conflict"}, 409)
        except PermissionError as exc:
            handler.send_json(app.forbidden_body(exc), 403)
        except chapter_insert.InsertBusy:
            handler.send_json({"error": "chapter insert in progress"}, 503)
        except chapter_insert.InsertFailed:
            handler.send_json({"error": "insert failed"}, 500)
        return True
    return False
