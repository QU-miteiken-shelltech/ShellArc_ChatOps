"""Discord ダークテーマ風の配色と Qt スタイルシート。"""

from __future__ import annotations

import hashlib
import sys

# ---- 配色 (Discord ダークテーマ準拠) ------------------------------------------
BG_TERTIARY = "#1e1f22"     # 最も暗い (ユーザーパネル・入力の外側)
BG_SECONDARY = "#2b2d31"    # サイドバー
BG_SECONDARY_ALT = "#232428"
BG_PRIMARY = "#313338"      # チャット背景
BG_INPUT = "#383a40"
BG_HOVER = "#2e3035"        # メッセージホバー
BG_MODIFIER_HOVER = "#35373c"
BG_MODIFIER_SELECTED = "#404249"
TEXT_NORMAL = "#dbdee1"
TEXT_MUTED = "#949ba4"
TEXT_LINK = "#00a8fc"
HEADER_PRIMARY = "#f2f3f5"
INTERACTIVE_NORMAL = "#b5bac1"
BLURPLE = "#5865f2"
BLURPLE_HOVER = "#4752c4"
GREEN = "#23a55a"
RED = "#f23f43"
YELLOW = "#f0b232"
MENTION_BG = "rgba(240, 178, 50, 0.10)"

# 先頭は OS に標準で入っているフォントにする (無いフォントが先頭だと Qt が警告を出し、探す時間もかかる)
_OS_FONT = {"darwin": "'Hiragino Sans'", "win32": "'Yu Gothic UI'"}.get(sys.platform, "'Noto Sans CJK JP'")
FONT_FAMILY = (f"{_OS_FONT}, 'Noto Sans JP', 'Meiryo UI', "
               "'Segoe UI', 'Noto Color Emoji', 'Segoe UI Emoji', 'Apple Color Emoji', sans-serif")

AVATAR_COLORS = ["#5865f2", "#3ba55c", "#faa61a", "#ed4245", "#eb459e", "#747f8d", "#1abc9c", "#9b59b6"]


def avatar_color(user_id: str) -> str:
    h = int(hashlib.md5(user_id.encode()).hexdigest(), 16)
    return AVATAR_COLORS[h % len(AVATAR_COLORS)]


APP_QSS = f"""
* {{
    font-family: {FONT_FAMILY};
    font-size: 14px;
    color: {TEXT_NORMAL};
}}
QWidget#LoginPage, QWidget#ChatCenter {{ background: {BG_PRIMARY}; }}
QToolTip {{
    background: #111214; color: {TEXT_NORMAL}; border: none; padding: 6px 8px; border-radius: 4px;
}}

/* ---------- スクロールバー (細く・Discord 風) ---------- */
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BG_TERTIARY}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ height: 0; }}
QScrollArea {{ border: none; background: transparent; }}

/* ---------- チャンネルサイドバー ---------- */
QFrame#ChannelView {{ background: {BG_SECONDARY}; }}
QWidget#ChannelListBody {{ background: {BG_SECONDARY}; }}
QToolButton#ServerHeader {{
    background: {BG_SECONDARY}; border: none; border-bottom: 1px solid {BG_TERTIARY};
    color: {HEADER_PRIMARY}; font-weight: 700; font-size: 15px; text-align: left; padding: 0 16px;
}}
QToolButton#ServerHeader:hover {{ background: {BG_MODIFIER_HOVER}; }}
QToolButton#ServerHeader::menu-indicator {{ image: none; }}

QLabel#CategoryName {{ font-size: 12px; font-weight: 700; }}
QToolButton#CategoryAdd {{ border: none; color: {TEXT_MUTED}; font-size: 16px; background: transparent; }}
QToolButton#CategoryAdd:hover {{ color: {TEXT_NORMAL}; }}

QFrame#ChannelChip {{ border-radius: 4px; background: transparent; }}
QFrame#ChannelChip:hover {{ background: {BG_MODIFIER_HOVER}; }}
QFrame#ChannelChip[selected="true"] {{ background: {BG_MODIFIER_SELECTED}; }}
QLabel#ChipBadge {{
    background: {RED}; color: white; border-radius: 8px; font-size: 11px; font-weight: 700;
    padding: 0 5px; min-width: 6px;
}}
QFrame#UnreadPill {{ background: {HEADER_PRIMARY}; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}

QFrame#UserPanel {{ background: {BG_SECONDARY_ALT}; }}
QLabel#UserPanelName {{ color: {HEADER_PRIMARY}; font-weight: 600; font-size: 14px; }}
QLabel#UserPanelId {{ color: {TEXT_MUTED}; font-size: 12px; }}
QToolButton#UserPanelButton {{ border: none; border-radius: 4px; font-size: 16px; padding: 4px; }}
QToolButton#UserPanelButton:hover {{ background: {BG_MODIFIER_HOVER}; }}
QToolButton#UserPanelButton::menu-indicator {{ image: none; }}

/* ---------- チャンネルヘッダー ---------- */
QFrame#ChannelHeader {{ background: {BG_PRIMARY}; border-bottom: 1px solid {BG_TERTIARY}; }}
QLabel#ChannelHeaderHash {{ color: {TEXT_MUTED}; font-size: 22px; }}
QLabel#ChannelHeaderName {{ color: {HEADER_PRIMARY}; font-weight: 700; font-size: 16px; }}
QLabel#ChannelHeaderTopic {{ color: {TEXT_MUTED}; font-size: 13px; }}
QFrame#HeaderDivider {{ background: {BG_MODIFIER_SELECTED}; }}

/* ---------- チャットエリア ---------- */
QWidget#ChatAreaBody {{ background: {BG_PRIMARY}; }}
QLabel#WelcomeIcon {{
    background: {BG_MODIFIER_SELECTED}; color: {HEADER_PRIMARY}; border-radius: 34px; font-size: 40px;
}}
QLabel#WelcomeTitle {{ color: {HEADER_PRIMARY}; font-size: 30px; font-weight: 800; }}
QLabel#WelcomeText {{ color: {TEXT_MUTED}; font-size: 15px; }}
QLabel#LoadingLabel {{ color: {TEXT_MUTED}; padding: 12px; }}

/* ---------- メッセージ ---------- */
QFrame#MessageWidget {{ background: transparent; border-left: 2px solid transparent; }}
QFrame#MessageWidget[hovered="true"] {{ background: {BG_HOVER}; }}
QFrame#MessageWidget[mentioned="true"] {{ background: {MENTION_BG}; border-left: 2px solid {YELLOW}; }}
QFrame#MessageWidget[replying="true"] {{ background: rgba(88, 101, 242, 0.10); border-left: 2px solid {BLURPLE}; }}
QFrame#MessageWidget[flash="true"] {{ background: rgba(88, 101, 242, 0.20); }}
QLabel#MsgAuthor {{ font-weight: 600; font-size: 15px; color: {HEADER_PRIMARY}; }}
QLabel#MsgTime {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#MsgGutterTime {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#MsgTag {{
    background: {BLURPLE}; color: white; font-size: 10px; font-weight: 700; border-radius: 3px; padding: 0 4px;
}}
QLabel#MsgBody {{ color: {TEXT_NORMAL}; font-size: 15px; }}
QLabel#MsgBody[pending="true"] {{ color: {TEXT_MUTED}; }}
QLabel#MsgBody[failed="true"] {{ color: {RED}; }}
QLabel#MsgSystem {{ color: {TEXT_MUTED}; font-size: 14px; }}
QLabel#MsgLocalNote {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#MsgError {{ color: {RED}; font-size: 12px; }}
QLabel#ReplyPreview {{ color: {TEXT_MUTED}; font-size: 13px; }}
QFrame#DateDivider QLabel {{ color: {TEXT_MUTED}; font-size: 12px; font-weight: 600; }}
QFrame#DateLine {{ background: {BG_MODIFIER_SELECTED}; max-height: 1px; min-height: 1px; }}

QFrame#HoverToolbar {{
    background: {BG_PRIMARY}; border: 1px solid {BG_TERTIARY}; border-radius: 6px;
}}
QToolButton#HoverButton {{ border: none; border-radius: 4px; font-size: 16px; padding: 4px 6px; background: transparent; }}
QToolButton#HoverButton:hover {{ background: {BG_MODIFIER_HOVER}; }}

QPushButton#ReactionChip {{
    background: {BG_SECONDARY}; border: 1px solid transparent; border-radius: 8px;
    padding: 2px 6px; font-size: 14px; color: {TEXT_NORMAL};
}}
QPushButton#ReactionChip:hover {{ border: 1px solid {BG_MODIFIER_SELECTED}; }}
QPushButton#ReactionChip:checked {{
    background: rgba(88, 101, 242, 0.15); border: 1px solid {BLURPLE}; color: #c9cdfb;
}}
QPushButton#ReactionAdd {{
    background: {BG_SECONDARY}; border: 1px solid transparent; border-radius: 8px; padding: 2px 8px;
    color: {TEXT_MUTED};
}}
QPushButton#ReactionAdd:hover {{ border: 1px solid {BG_MODIFIER_SELECTED}; color: {TEXT_NORMAL}; }}

QFrame#FileBox {{ background: {BG_SECONDARY}; border: 1px solid {BG_TERTIARY}; border-radius: 8px; }}
QLabel#FileName {{ color: {TEXT_LINK}; font-size: 15px; }}
QLabel#FileSize {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#ImageAttachment {{ border-radius: 8px; background: {BG_SECONDARY}; }}

/* ---------- 入力バー ---------- */
QFrame#MessageTypeBar {{ background: {BG_PRIMARY}; }}
QFrame#TypeBox {{ background: {BG_INPUT}; border-radius: 8px; }}
QFrame#ReplyBanner {{ background: {BG_SECONDARY}; border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QFrame#ReplyBanner QLabel {{ color: {TEXT_MUTED}; font-size: 13px; }}
QPlainTextEdit#TypeEdit {{
    background: transparent; border: none; color: {TEXT_NORMAL}; font-size: 15px;
    selection-background-color: {BLURPLE};
}}
QToolButton#TypeBarButton {{ border: none; color: {INTERACTIVE_NORMAL}; font-size: 20px; background: transparent; padding: 2px 6px; }}
QToolButton#TypeBarButton:hover {{ color: {HEADER_PRIMARY}; }}
QPushButton#MentionToggle {{ border: none; background: transparent; color: {TEXT_MUTED}; font-weight: 700; }}
QPushButton#MentionToggle:checked {{ color: {TEXT_LINK}; }}
QFrame#AttachChip {{ background: {BG_SECONDARY}; border-radius: 6px; }}

QFrame#MentionPopup {{ background: {BG_SECONDARY}; border: 1px solid {BG_TERTIARY}; border-radius: 8px; }}
QListWidget#MentionList {{ background: transparent; border: none; outline: none; }}
QListWidget#MentionList::item {{ padding: 6px 8px; border-radius: 4px; }}
QListWidget#MentionList::item:selected {{ background: {BG_MODIFIER_SELECTED}; }}
QListWidget#MentionList::item:hover {{ background: {BG_MODIFIER_HOVER}; }}

QFrame#EmojiPicker {{ background: {BG_SECONDARY}; border: 1px solid {BG_TERTIARY}; border-radius: 8px; }}
QToolButton#EmojiButton {{ border: none; font-size: 22px; border-radius: 4px; padding: 2px; background: transparent; }}
QToolButton#EmojiButton:hover {{ background: {BG_MODIFIER_SELECTED}; }}

/* ---------- ダイアログ / 汎用 ---------- */
QDialog {{ background: {BG_PRIMARY}; }}
QLabel#DialogTitle {{ color: {HEADER_PRIMARY}; font-size: 22px; font-weight: 700; }}
QLabel#DialogSub {{ color: {TEXT_MUTED}; font-size: 13px; }}
QLabel#FieldLabel {{ color: {INTERACTIVE_NORMAL}; font-size: 12px; font-weight: 700; }}
QLineEdit, QComboBox, QSpinBox {{
    background: {BG_TERTIARY}; border: none; border-radius: 4px; padding: 8px; color: {TEXT_NORMAL};
    selection-background-color: {BLURPLE};
}}
QComboBox QAbstractItemView {{ background: {BG_SECONDARY}; selection-background-color: {BG_MODIFIER_SELECTED}; }}
QPushButton {{
    background: {BG_MODIFIER_SELECTED}; border: none; border-radius: 4px; padding: 8px 16px; color: white;
}}
QPushButton:hover {{ background: #4e5058; }}
QPushButton#Primary {{ background: {BLURPLE}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {BLURPLE_HOVER}; }}
QPushButton#Primary:disabled {{ background: #3c4270; color: {TEXT_MUTED}; }}
QPushButton#Danger {{ background: #da373c; }}
QPushButton#Danger:hover {{ background: #a12828; }}
QPushButton#Link {{ background: transparent; color: {TEXT_LINK}; padding: 0; }}
QCheckBox {{ color: {TEXT_NORMAL}; spacing: 8px; }}
QListWidget {{ background: {BG_SECONDARY}; border: none; border-radius: 4px; outline: none; }}
QListWidget::item {{ padding: 6px; border-radius: 4px; }}
QListWidget::item:selected {{ background: {BG_MODIFIER_SELECTED}; color: {HEADER_PRIMARY}; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {TEXT_MUTED}; padding: 8px 14px; }}
QTabBar::tab:selected {{ color: {HEADER_PRIMARY}; border-bottom: 2px solid {BLURPLE}; }}
QMenu {{ background: #111214; border: none; border-radius: 4px; padding: 6px; }}
QMenu::item {{ padding: 6px 24px 6px 10px; border-radius: 2px; color: {INTERACTIVE_NORMAL}; }}
QMenu::item:selected {{ background: {BLURPLE}; color: white; }}
QMenu::separator {{ height: 1px; background: {BG_MODIFIER_SELECTED}; margin: 4px 6px; }}
QLabel#StatusBanner {{ background: {BLURPLE}; color: white; padding: 4px 12px; font-size: 13px; }}
"""


def repolish(widget) -> None:
    """動的プロパティを変えたあとにスタイルを再適用する。"""
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)
    widget.update()
