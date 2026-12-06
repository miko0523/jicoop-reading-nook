"""章节素材（横幅/语音）的维护权判定。

放行两种人，别的一律 PermissionError：
1. 原作者——writing_nook 书、作者（meta.author_id，旧书按显示名唯一反查）等于调用方（chapter_revision.assert_book_author）；
2. 导入书的素材维护人——meta.source == "imported" 且调用方在 meta.media_editors 里。

media_editors 的边界（都写死在 is_media_editor）：
- 只对 imported 书生效；writing_nook 书即使写了这个字段也不放行非作者；
- 字段必须是「非空字符串组成的数组」，缺省、非数组、含非字符串/空串一律当没有，不做宽松解释；
- 只管素材：revise / publish / 任何正文写入仍走 assert_book_author，对 media editor 照旧 403。
"""
import book_notes
import chapter_revision


def is_media_editor(meta, actor):
    """导入书的素材维护人？字段畸形一律 False。"""
    if not book_notes.is_imported(meta):
        return False
    editors = meta.get("media_editors")
    if not isinstance(editors, list) or not editors:
        return False
    if any(not isinstance(item, str) or not item for item in editors):
        return False
    return actor in editors


def assert_media_access(meta, actor):
    """素材上架权限：导入书的 media editor，或原作者；其余 PermissionError。"""
    if is_media_editor(meta, actor):
        return
    chapter_revision.assert_book_author(meta, actor)
