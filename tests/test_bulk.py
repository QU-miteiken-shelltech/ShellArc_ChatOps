"""Python による一括作成のテスト。"""

import pytest

from shellarc_chatops.chat.bulk_script import MAX_CHANNELS, BulkScriptError, run_script

LOOP = """for i in range(1, 101):
    make_channel(display=f"channel{i}", pivot=f"pivot_{i}")
"""


def test_loop():
    out = run_script(LOOP)
    assert len(out) == 100
    assert (out[0].name, out[0].pivot, out[-1].name, out[-1].pivot) == ("channel1", "pivot_1", "channel100", "pivot_100")
    assert run_script("make_channel('My Room', category='開発')")[0].name == "my-room"


def test_smart_quotes_are_fixed_only_when_needed():
    assert run_script("make_channel(display=f”a”)")[0].name == "a"
    assert run_script("make_channel('a', topic='“x”')")[0].topic == "“x”"


@pytest.mark.parametrize("code, expected", [
    ("make_channel('a'", "1 行目: 文法エラー"),
    ("x = 1\nmake_channel(x)", "2 行目: TypeError"),
    ("make_channel('  ')", "display が空"),
    ("pass", "一度も呼ばれていません"),
    ("raise SystemExit", "SystemExit"),
    ("input()", "input"),
    (f"for i in range({MAX_CHANNELS + 1}): make_channel(str(i))", str(MAX_CHANNELS)),
])
def test_errors(code, expected):
    with pytest.raises(BulkScriptError, match=expected):
        run_script(code)


def test_infinite_loop_is_stopped():
    with pytest.raises(BulkScriptError, match="無限ループ"):
        run_script("while True:\n    try:\n        pass\n    except Exception:\n        pass", timeout=0.2)
