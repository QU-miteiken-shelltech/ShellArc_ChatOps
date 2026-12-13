"""Qt / nio に依存しない (またはスタブで足りる) 部分の単体テスト。

実行: python -m pytest tests
"""

from shellarc_chatops.chat.event_parser import ParseContext, parse_event, strip_reply_fallback
from shellarc_chatops.chat.formatting import MessageRenderer, markdown_to_html
from shellarc_chatops.chat.mention import active_mentions, build_text_content
from shellarc_chatops.chat.models import (
    ChatMessage, EditEvent, MentionTarget, ReactionEvent, RedactionEvent, Role, RoleSet, SendState,
)
from shellarc_chatops.chat.timeline_store import TimelineStore, widget_key

ME = "@me:matrix.org"
ALICE = "@alice:matrix.org"
BOB = "@bob:matrix.org"
CTX = ParseContext(ME, lambda uid: {ALICE: "Alice", BOB: "Bob", ME: "Me"}.get(uid, uid))


def roles() -> RoleSet:
    rs = RoleSet(roles=[Role("r_mod", "Moderator", "#e91e63", 50), Role("r_dev", "Dev", "#3498db", 0)])
    rs.assignments = {ALICE: ["r_mod"], BOB: ["r_dev", "r_mod"], ME: ["r_dev"]}
    return rs


# ---------------------------------------------------------------- models
def test_roleset_roundtrip_and_queries():
    rs = roles()
    rs2 = RoleSet.from_content(rs.to_content())
    assert [r.name for r in rs2.roles] == ["Moderator", "Dev"]
    assert rs2.top_role(BOB).role_id == "r_mod"          # 一覧の先頭が優先
    assert rs2.color_for(ALICE) == "#e91e63"
    assert rs2.power_for(BOB) == 50
    assert sorted(rs2.users_with_role("r_mod")) == [ALICE, BOB]
    # 存在しないロール ID の割り当ては捨てられる
    bad = RoleSet.from_content({"roles": [{"id": "a", "name": "A"}], "assignments": {ALICE: ["zzz"]}})
    assert bad.assignments == {}


# ---------------------------------------------------------------- mention
def test_build_content_user_role_room_and_reply():
    text = "@Alice と @Moderator と @everyone **見て**"
    mentions = [MentionTarget("user", ALICE, "Alice"), MentionTarget("role", "r_mod", "Moderator"),
                MentionTarget("room", "@room", "everyone"), MentionTarget("user", BOB, "Removed")]
    reply = ChatMessage("!r", "$orig", BOB, "Bob", "元")
    c = build_text_content(text, mentions, roles(), ME, reply, True)
    assert c["body"] == text
    assert c["format"] == "org.matrix.custom.html"
    assert '<a href="https://matrix.to/#/@alice:matrix.org">Alice</a>' in c["formatted_body"]
    assert "<strong>見て</strong>" in c["formatted_body"]
    # ロールは所持者に展開・返信相手も含む・本文から消えたメンションは含まない
    assert c["m.mentions"]["user_ids"] == sorted([ALICE, BOB])
    assert c["m.mentions"]["room"] is True
    assert c["org.chatops.role_mentions"] == ["r_mod"]
    assert c["m.relates_to"] == {"m.in_reply_to": {"event_id": "$orig"}}


def test_build_content_plain_has_no_html_and_excludes_self():
    c = build_text_content("こんにちは", [MentionTarget("user", ME, "Me")], RoleSet(), ME)
    assert "formatted_body" not in c
    assert c["m.mentions"] == {}


def test_pill_placeholder_does_not_break_overlapping_names():
    ms = [MentionTarget("user", "@al:matrix.org", "Al"), MentionTarget("user", ALICE, "Alice")]
    c = build_text_content("@Alice @Al", ms, RoleSet(), ME)
    fb = c["formatted_body"]
    assert fb.count("<a href=") == 2
    assert "matrix.to/#/@alice:matrix.org\">Alice</a>" in fb


def test_active_mentions_dedup():
    t = MentionTarget("user", ALICE, "Alice")
    assert active_mentions("@Alice hi", [t, t]) == [t]
    assert active_mentions("hi", [t]) == []


# ---------------------------------------------------------------- markdown / render
def test_markdown():
    h = markdown_to_html("a **b** *c* `d<e>` ~~s~~ ||sp|| https://x.org/a?b=1\n> q")
    assert "<strong>b</strong>" in h and "<em>c</em>" in h
    assert "<code>d&lt;e&gt;</code>" in h and "<del>s</del>" in h
    assert 'data-mx-spoiler' in h and '<a href="https://x.org/a?b=1">' in h
    assert "<blockquote>q</blockquote>" in h
    assert "<pre><code>x = 1</code></pre>" in markdown_to_html("```py\nx = 1\n```")


def test_render_sanitizes_and_styles_mentions():
    r = MessageRenderer(CTX.name_of)
    r.my_user_id = ME
    r.set_roles(roles())
    msg = ChatMessage("!r", "$1", ALICE, "Alice", "x",
                      formatted_body='<script>alert(1)</script><mx-reply>old</mx-reply>'
                                     '<a href="https://matrix.to/#/@me:matrix.org">Me</a> @Dev '
                                     '<a href="javascript:bad()">j</a>')
    out = r.render_body(msg)
    assert "<script>" not in out and "old" not in out and "javascript" not in out
    assert 'href="mention:@me:matrix.org"' in out and "@Me" in out
    assert "@Dev</span>" in out


def test_is_mentioning_me():
    r = MessageRenderer()
    r.my_user_id = ME
    r.set_roles(roles())
    assert r.is_mentioning_me(ChatMessage("!r", "$1", ALICE, "A", "x", mentioned_user_ids={ME}))
    assert r.is_mentioning_me(ChatMessage("!r", "$2", ALICE, "A", "x", role_mentions=["r_dev"]))
    assert not r.is_mentioning_me(ChatMessage("!r", "$3", ALICE, "A", "x", role_mentions=["r_mod"]))
    assert not r.is_mentioning_me(ChatMessage("!r", "$4", ME, "Me", "x", mentions_room=True))


# ---------------------------------------------------------------- parser
def _ev(**kw):
    base = {"event_id": "$e", "sender": ALICE, "origin_server_ts": 1000, "type": "m.room.message"}
    base.update(kw)
    return base


def test_parse_text_reply_and_mentions():
    ev = _ev(content={"msgtype": "m.text", "body": "> <@bob:matrix.org> 元\n\n返事",
                      "m.relates_to": {"m.in_reply_to": {"event_id": "$orig"}},
                      "m.mentions": {"user_ids": [ME]}},
             unsigned={"transaction_id": "t1"})
    m = parse_event(ev, "!r", CTX)
    assert isinstance(m, ChatMessage)
    assert m.body == "返事" and m.reply_to.event_id == "$orig"
    assert m.mentioned_user_ids == {ME} and m.txn_id == "t1" and m.sender_name == "Alice"


def test_parse_image_reaction_redaction_edit_encrypted_member():
    img = parse_event(_ev(content={"msgtype": "m.image", "body": "a.png", "url": "mxc://s/id",
                                   "info": {"mimetype": "image/png", "size": 3, "w": 10, "h": 5}}), "!r", CTX)
    assert img.body == "" and img.attachments[0].is_image and img.attachments[0].width == 10
    rx = parse_event(_ev(type="m.reaction", content={"m.relates_to": {
        "rel_type": "m.annotation", "event_id": "$t", "key": "👍"}}), "!r", CTX)
    assert isinstance(rx, ReactionEvent) and rx.key == "👍"
    rd = parse_event(_ev(type="m.room.redaction", redacts="$t", content={}), "!r", CTX)
    assert isinstance(rd, RedactionEvent) and rd.redacts == "$t"
    ed = parse_event(_ev(content={"body": "* new", "m.new_content": {"body": "new"},
                                  "m.relates_to": {"rel_type": "m.replace", "event_id": "$t"}}), "!r", CTX)
    assert isinstance(ed, EditEvent) and ed.new_body == "new"
    enc = parse_event(_ev(type="m.room.encrypted", content={"ciphertext": "x"}), "!r", CTX)
    assert enc.encrypted
    join = parse_event(_ev(type="m.room.member", state_key=BOB, content={"membership": "join"}), "!r", CTX)
    assert join.is_system and "参加" in join.body
    assert parse_event(_ev(content={"body": "x"}, unsigned={"redacted_because": {}}), "!r", CTX) is None


def test_strip_reply_fallback_keeps_normal_quotes():
    assert strip_reply_fallback("> 普通の引用\n本文") == "> 普通の引用\n本文"


# ---------------------------------------------------------------- timeline store
def test_store_echo_reaction_redaction_edit_reply():
    st = TimelineStore()
    added, updated, removed, needed = [], [], [], []
    st.message_added.connect(lambda r, m, i: added.append((m.key, i)))
    st.message_updated.connect(lambda r, m: updated.append(m.key))
    st.message_removed.connect(lambda r, k: removed.append(k))
    st.reply_target_needed.connect(lambda r, e: needed.append(e))

    a = ChatMessage("!r", "$a", ALICE, "Alice", "hello", timestamp=100)
    st.ingest("!r", [a], live=True)
    # 先に届いたリアクション (対象が後から来る)
    st.ingest("!r", [ReactionEvent("!r", "$rx", "$b", "👍", ALICE)], live=True)
    b = ChatMessage("!r", "$b", BOB, "Bob", "world", timestamp=200)
    st.ingest("!r", [b], live=True)
    assert st.get("!r", "$b").reactions == {"👍": {ALICE: "$rx"}}
    # 履歴 (古い) は先頭に挿入される
    old = ChatMessage("!r", "$old", BOB, "Bob", "old", timestamp=50)
    st.ingest("!r", [old], live=False)
    assert added[-1] == ("$old", 0)

    # ローカルエコー → sync で本物が届く
    echo = ChatMessage("!r", "txn1", ME, "Me", "mine", timestamp=300, txn_id="txn1")
    st.add_local_echo(echo)
    assert echo.send_state == SendState.PENDING
    real = ChatMessage("!r", "$real", ME, "Me", "mine", timestamp=301, txn_id="txn1")
    st.ingest("!r", [real], live=True)
    assert st.get("!r", "$real") is echo and echo.send_state == SendState.SENT
    assert widget_key(echo) == "txn1"
    st.confirm_echo("!r", "txn1", "$real")   # 二重確定しても壊れない
    assert len([m for m in st.messages("!r") if m.body == "mine"]) == 1

    # 返信先が未取得 → 取得要求 → 提供
    rep = ChatMessage("!r", "$rep", ALICE, "Alice", "re", timestamp=400)
    from shellarc_chatops.chat.models import ReplyInfo
    rep.reply_to = ReplyInfo("$gone")
    st.ingest("!r", [rep], live=True)
    assert needed == ["$gone"]
    st.provide_reply_target("!r", None, "$gone")
    assert rep.reply_to.resolved
    # 既知の返信先は即時解決
    rep2 = ChatMessage("!r", "$rep2", ALICE, "Alice", "re2", timestamp=500, reply_to=ReplyInfo("$a"))
    st.ingest("!r", [rep2], live=True)
    assert rep2.reply_to.preview == "hello" and rep2.reply_to.sender == ALICE

    # 編集 (本人のみ有効)
    st.ingest("!r", [EditEvent("!r", "$ed", "$a", BOB, "hacked")], live=True)
    assert st.get("!r", "$a").body == "hello"
    st.ingest("!r", [EditEvent("!r", "$ed2", "$a", ALICE, "edited")], live=True)
    assert st.get("!r", "$a").body == "edited" and st.get("!r", "$a").edited

    # リアクション取り消し・メッセージ削除
    st.ingest("!r", [RedactionEvent("!r", "$x", "$rx")], live=True)
    assert st.get("!r", "$b").reactions == {}
    st.ingest("!r", [RedactionEvent("!r", "$y", "$b")], live=True)
    assert "$b" in removed and st.get("!r", "$b") is None
    assert st.last_server_event_id("!r") == "$rep2"


def test_override_local_messages():
    from shellarc_chatops.chat.chat_override import ChatOpChatOverride
    st = TimelineStore()
    ov = ChatOpChatOverride(st, lambda: "!cur")
    m = ov.post_system("hi", level="warning")
    assert m.room_id == "!cur" and m.is_local and m.author_tag == "SYSTEM"
    assert st.get("!cur", m.event_id) is m
    ov.edit(m, "changed", note=None)
    assert m.body == "changed" and m.local_note is None and m.author_tag == "SYSTEM"
    fake = ov.post_as(ALICE, "Alice", "なりすまし表示", room_id="!other")
    assert fake.author_tag is None and fake.local_note is None
    ov.add_reaction(fake, "🎉")
    assert "🎉" in fake.reactions
    ov.clear("!cur")
    assert st.get("!cur", m.event_id) is None and ov.messages() == [fake]
    assert st.server_message_count("!other") == 0


def test_store_confirm_before_sync_and_failure():
    st = TimelineStore()
    upd = []
    st.message_updated.connect(lambda r, m: upd.append(widget_key(m)))
    echo = ChatMessage("!r", "t9", ME, "Me", "x", timestamp=10, txn_id="t9")
    st.add_local_echo(echo)
    st.confirm_echo("!r", "t9", "$srv")
    st.ingest("!r", [ChatMessage("!r", "$srv", ME, "Me", "x", timestamp=11, txn_id="t9")], live=True)
    assert len(st.messages("!r")) == 1 and upd == ["t9"]
    e2 = ChatMessage("!r", "t10", ME, "Me", "y", timestamp=20, txn_id="t10")
    st.add_local_echo(e2)
    st.fail_echo("!r", "t10", "boom")
    assert e2.send_state == SendState.FAILED and e2.send_error == "boom"
    st.retry_echo("!r", "t10")
    assert e2.send_state == SendState.PENDING


def test_power_v12_creators():
    import asyncio
    from shellarc_chatops.chat.power import CREATOR_LEVEL, effective_level, room_creators, version_has_creator_power

    class _Resp:
        def __init__(self, events):
            self.events = events

    class _Client:
        def __init__(self, version):
            self.version = version

        async def room_get_state(self, _rid):
            return _Resp([{"type": "m.room.create", "state_key": "", "sender": ME,
                           "content": {"room_version": self.version, "additional_creators": [ALICE]}}])

    assert version_has_creator_power("12") and version_has_creator_power("org.matrix.hydra.11")
    assert not version_has_creator_power("11") and not version_has_creator_power(None)
    assert asyncio.run(room_creators(_Client("12"), "!r")) == {ME, ALICE}
    assert asyncio.run(room_creators(_Client("10"), "!r")) == set()
    pl = {"users": {BOB: 50}, "users_default": 0}
    assert effective_level(ME, pl, {ME}) == CREATOR_LEVEL
    assert effective_level(BOB, pl, {ME}) == 50 and effective_level(ALICE, pl, set()) == 0


# ---------------------------------------------------------------- 回帰テスト
def test_urls_are_not_broken_by_markdown():
    for url in ("https://ex.com/a__b__c", "https://ex.com/~~a~~b", "https://ex.com/*a*"):
        assert markdown_to_html(url) == f'<a href="{url}">{url}</a>'
    assert markdown_to_html("<https://ex.com/x>") == '&lt;<a href="https://ex.com/x">https://ex.com/x</a>&gt;'
    assert markdown_to_html("**https://ex.com**.") == '<strong><a href="https://ex.com">https://ex.com</a></strong>.'


def test_parse_tolerates_wrong_types():
    for content in ({"msgtype": "m.file", "body": "f", "info": {"size": "big", "w": "10"}},
                    {"msgtype": "m.text", "body": "x", "m.relates_to": "zzz"},
                    {"msgtype": "m.text", "body": "x", "m.mentions": {"user_ids": 5}},
                    {"msgtype": "m.text", "body": "x", "org.chatops.role_mentions": 1}):
        assert isinstance(parse_event(_ev(content=content), "!r", CTX), ChatMessage)


def test_later_reply_to_fetched_target_is_resolved():
    from shellarc_chatops.chat.models import ReplyInfo
    st = TimelineStore()
    for i, target in enumerate((ChatMessage("!r", "$old", BOB, "Bob", "orig", timestamp=0), None)):
        eid = f"$t{i}"
        st.ingest("!r", [ChatMessage("!r", f"$a{i}", ALICE, "A", "x", reply_to=ReplyInfo(eid))], True)
        st.provide_reply_target("!r", target, eid)
        later = ChatMessage("!r", f"$b{i}", ALICE, "A", "y", reply_to=ReplyInfo(eid))
        st.ingest("!r", [later], True)
        assert later.reply_to.resolved and later.reply_to.preview
