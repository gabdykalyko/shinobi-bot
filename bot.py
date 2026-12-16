"""Shinobi: chat stats for a friends' group.

Ninja ranks for activity, a swear meter and weekly results.
Only counters are stored, never message texts.
"""

import contextlib
import datetime as dt
import functools
import html
import logging
import os
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

import sentry_sdk
from sentry_sdk.integrations.httpx import HttpxIntegration
from telegram import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

TZ = ZoneInfo(os.environ.get("BOT_TZ", "Asia/Almaty"))
DB_PATH = os.environ.get("DB_PATH", "shinobi.db")
REPORT_WEEKDAY = 6  # Sunday
REPORT_AT = "20:00"
HOKAGE_MIN = 100  # messages before anyone can be Hokage
# Optional allowlist: when set (ids separated by commas or spaces), the bot leaves every other group.
ALLOWED_CHATS = frozenset(int(x) for x in os.environ.get("ALLOWED_CHAT_IDS", "").replace(",", " ").split())
RETENTION_DAYS = 30  # a group's stats are deleted this long after the bot was removed from it

# Limits that keep one member from filling the database or flooding the chat.
MAX_WORD_LEN = 32  # longer swear "words" are counted but not stored
MAX_WORDS_PER_MESSAGE = 10  # distinct swear words stored from one message
MAX_WORDS_PER_MEMBER = 300  # distinct swear words stored per member; known ones keep counting
MAX_QUERY_LEN = 64  # "/stats <name>"
COMMAND_LIMIT, COMMAND_WINDOW = 5, 60.0  # commands per member per chat in that many seconds

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(__name__)

RANKS = [  # (messages needed, emoji, title)
    (0, "🥚", "Академия"),
    (50, "🥷", "Генин"),
    (300, "⚔️", "Чунин"),
    (1000, "🎖", "Джонин"),
    (3000, "🎭", "АНБУ"),
]
HOKAGE = ("👒", "Хокаге")

SWEAR_DAY_MILESTONES = {
    5: "🙊 {name}, уже 5 матов за сегодня. Разминаемся?",
    10: "🧼 {name}, уже 10 матов за сегодня. Мыло принести?",
    25: "🤬 {name}: 25 матов за день. Хокаге смотрит на тебя с осуждением.",
    50: "🔥 {name}, 50 матов за день! Это уже запретная техника.",
    100: "☠️ {name}: 100 матов за день. Легенда. Записываем в свиток.",
}

# Group settings: presets, so nobody has to type numbers.
PACES = {  # rank thresholds multiplied by
    "fast": ("⚡ Быстро", 0.5),
    "normal": ("🚶 Обычно", 1.0),
    "slow": ("🐢 Медленно", 2.0),
}
SWEAR_LEVELS = {  # daily swear counts the bot comments on
    "off": ("🔇 Выкл", ()),
    "rare": ("Редко", (25, 100)),
    "normal": ("Обычно", (10, 25, 50, 100)),
    "often": ("Часто", (5, 10, 25, 50, 100)),
}
DEFAULT_PACE, DEFAULT_SWEARS = "normal", "normal"


MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]

WELCOME = (
    "🥷 Всем привет, шиноби! Теперь я веду статистику чата:\n\n"
    "• Ранги за активность: 🥚 Академия → 🥷 Генин (50) → ⚔️ Чунин (300) → 🎖 Джонин (1000) → 🎭 АНБУ (3000). "
    "Самый активный в чате — 👒 Хокаге.\n"
    "• Матометр: считаю маты, по воскресеньям в 20:00 подвожу итоги недели.\n\n"
    "Команды: /stats — моя статистика (/stats Олег или ответом на сообщение — чужая), /chat — весь чат, "
    "/top — рейтинг, /mat — матометр, "
    "/settings — настройки для админов, /forget — удалить свою статистику.\n\n"
    "🔒 Тексты сообщений я не храню, только счётчики и сами матные слова. Считаю с этого момента: историю чата я не вижу."
)
CANT_READ = (
    "\n\n⚠️ Сейчас я не вижу обычные сообщения, только команды. "
    "Сделайте меня админом группы (права можно не давать), и я начну считать."
)
PRIVATE_HELP = (
    "🥷 Я веду статистику группового чата: ранги за активность, матометр и итоги недели.\n\nДобавьте меня в группу и сделайте админом (права можно не давать), "
    "чтобы я видел сообщения."
)

GROUP_COMMANDS = [
    BotCommand("stats", "Моя статистика (или /stats Олег)"),
    BotCommand("chat", "Статистика всего чата"),
    BotCommand("top", "Рейтинг чата"),
    BotCommand("mat", "Матометр"),
    BotCommand("settings", "Настройки (для админов)"),
    BotCommand("forget", "Удалить мою статистику"),
    BotCommand("help", "Что я умею"),
]


# --- swears ------------------------------------------------------------------

# Word-level rules, so "употреблять" or "оскорблять" never count. Prefixes are listed explicitly because a free
# prefix would catch "страхуй" or "себе".
_HUI_PREFIX = r"(?:|о|об|от|на|по|до|за|ни|при|под|вы|рас|раз|с|у|недо|пере|про|из)"
_EB_PREFIX = r"(?:|о|у|об|объ|от|отъ|на|по|до|за|ни|при|под|подъ|вы|разъ|съ|въ|изъ|недо|пере|про)"
SWEAR_RULES = [
    re.compile(_HUI_PREFIX + r"ху[йеияю]\w*"),
    re.compile(r"\w*пизд\w*"),
    re.compile(_EB_PREFIX + r"еб(?:[аеилнотушыя]\w*)?"),
    re.compile(r"долбо(?:еб|ящ)\w*"),
    re.compile(r"бля(?:[дтх]\w*)?"),
    re.compile(r"сук(?:а|и|у|е|ой|ин\w*)"),
    re.compile(r"сучар\w*"),
    re.compile(r"муд(?:ак|ач|ил|оз)\w*"),
    re.compile(r"пид(?:о|а)?р\w*"),
    re.compile(r"г[ао]ндон\w*"),
    re.compile(r"залуп\w*"),
    re.compile(r"шлюх\w*"),
    re.compile(r"(?:сіг|сиг)ей\w*"),
    re.compile(r"[қк]отақ\w*"),
    re.compile(r"(?:blya\w*|bl[ya]t\w*|\w*pizd\w*|nahu[iy]|xuy\w*|fuck\w*|shit)"),
]
_WORD = re.compile(r"[a-zа-яёәіңғүұқөһ]+")


def swear_words(text: str | None) -> list[str]:
    """The swear words in a text, lowercased; everything else is dropped."""
    if not text:
        return []
    words = _WORD.findall(text.lower().replace("ё", "е"))
    return [w for w in words if any(rule.fullmatch(w) for rule in SWEAR_RULES)]


def count_swears(text: str | None) -> int:
    return len(swear_words(text))


# --- ranks -------------------------------------------------------------------


def scaled(need: int, scale: float) -> int:
    return round(need * scale)


def rank_for(messages: int, scale: float = 1.0) -> tuple[str, str]:
    emoji, title = RANKS[0][1:]
    for need, e, t in RANKS:
        if messages >= scaled(need, scale):
            emoji, title = e, t
    return emoji, title


def next_rank(messages: int, scale: float = 1.0) -> tuple[str, int] | None:
    """(title of the next rank, messages still needed), or None at the top."""
    for need, emoji, title in RANKS:
        if messages < scaled(need, scale):
            return f"{emoji} {title}", scaled(need, scale) - messages
    return None


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many


def week_key(date: dt.date) -> str:
    year, week, _ = date.isocalendar()
    return f"{year}-W{week:02d}"


def esc(text: str) -> str:
    return html.escape(text or "")


# --- storage -----------------------------------------------------------------


_schema_ready: set[str] = set()


def connect() -> sqlite3.Connection:
    """A connection to DB_PATH; the schema is created and upgraded once per database, not on every message."""
    conn = sqlite3.connect(DB_PATH)
    if DB_PATH not in _schema_ready:
        create_schema(conn)
        _schema_ready.add(DB_PATH)
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    """Create the tables and add the columns newer versions need; existing data is never touched."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS members (
            chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, name TEXT,
            messages INTEGER NOT NULL DEFAULT 0, swears INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS weekly (
            chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, week TEXT NOT NULL,
            messages INTEGER NOT NULL DEFAULT 0, swears INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, week)
        );
        CREATE TABLE IF NOT EXISTS daily (
            chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL,
            swears INTEGER NOT NULL DEFAULT 0, messages INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, day)
        );
        CREATE TABLE IF NOT EXISTS swear_words (
            chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, word TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, word)
        );
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY, title TEXT, hokage_id INTEGER, report_week TEXT, pace TEXT, swear_level TEXT,
            left_at TEXT
        );
        """
    )
    have = {row[1] for row in conn.execute("PRAGMA table_info(chats)")}
    for column in ("pace", "swear_level", "left_at"):
        if column not in have:
            conn.execute(f"ALTER TABLE chats ADD COLUMN {column} TEXT")
    if "username" not in {row[1] for row in conn.execute("PRAGMA table_info(members)")}:
        conn.execute("ALTER TABLE members ADD COLUMN username TEXT")
    if "messages" not in {row[1] for row in conn.execute("PRAGMA table_info(daily)")}:
        conn.execute("ALTER TABLE daily ADD COLUMN messages INTEGER NOT NULL DEFAULT 0")


@contextlib.contextmanager
def db():
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def remember_chat(conn: sqlite3.Connection, chat_id: int, title: str | None) -> None:
    """The bot is in this chat: keep its title, and cancel a pending deletion if the bot was added back."""
    conn.execute(
        "INSERT INTO chats (chat_id, title) VALUES (?, ?) "
        "ON CONFLICT (chat_id) DO UPDATE SET title = excluded.title, left_at = NULL",
        (chat_id, title),
    )


STATS_TABLES = ("members", "weekly", "daily", "swear_words")


def mark_left(conn: sqlite3.Connection, chat_id: int, today: dt.date) -> None:
    conn.execute("UPDATE chats SET left_at = ? WHERE chat_id = ?", (today.isoformat(), chat_id))


def purge_left_chats(conn: sqlite3.Connection, today: dt.date) -> list[int]:
    """Delete everything about groups the bot left more than RETENTION_DAYS ago."""
    cutoff = (today - dt.timedelta(days=RETENTION_DAYS)).isoformat()
    gone = [row[0] for row in conn.execute("SELECT chat_id FROM chats WHERE left_at < ?", (cutoff,))]
    for chat_id in gone:
        for table in (*STATS_TABLES, "chats"):
            conn.execute(f"DELETE FROM {table} WHERE chat_id = ?", (chat_id,))
    return gone


def forget_member(conn: sqlite3.Connection, chat_id: int, user_id: int) -> None:
    """Delete one member's stats in one chat (/forget)."""
    for table in STATS_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
    conn.execute("UPDATE chats SET hokage_id = NULL WHERE chat_id = ? AND hokage_id = ?", (chat_id, user_id))


def move_chat(conn: sqlite3.Connection, old: int, new: int) -> None:
    """A group became a supergroup: move its stats to the new id, adding up rows the new id already has."""
    for table, key, columns, merge in (
        (
            "members",
            "user_id",
            "name, username, messages, swears",
            "messages = messages + excluded.messages, swears = swears + excluded.swears",
        ),
        (
            "weekly",
            "user_id, week",
            "messages, swears",
            "messages = messages + excluded.messages, swears = swears + excluded.swears",
        ),
        (
            "daily",
            "user_id, day",
            "messages, swears",
            "messages = messages + excluded.messages, swears = swears + excluded.swears",
        ),
        ("swear_words", "user_id, word", "count", "count = count + excluded.count"),
        (
            "chats",
            "",
            "title, hokage_id, report_week, pace, swear_level",
            "hokage_id = COALESCE(hokage_id, excluded.hokage_id), report_week = COALESCE(report_week, excluded.report_week), "
            "pace = COALESCE(pace, excluded.pace), swear_level = COALESCE(swear_level, excluded.swear_level)",
        ),
    ):
        names = ", ".join(n for n in (key, columns) if n)
        conflict = ", ".join(n for n in ("chat_id", key) if n)
        conn.execute(
            f"INSERT INTO {table} (chat_id, {names}) SELECT ?, {names} FROM {table} WHERE chat_id = ? "
            f"ON CONFLICT ({conflict}) DO UPDATE SET {merge}",
            (new, old),
        )
        conn.execute(f"DELETE FROM {table} WHERE chat_id = ?", (old,))


def chat_settings(conn: sqlite3.Connection, chat_id: int) -> tuple[str, str]:
    """(pace, swear level) of a chat; unknown or unset values fall back to the defaults."""
    row = conn.execute("SELECT pace, swear_level FROM chats WHERE chat_id = ?", (chat_id,)).fetchone() or (None, None)
    pace = row[0] if row[0] in PACES else DEFAULT_PACE
    swears = row[1] if row[1] in SWEAR_LEVELS else DEFAULT_SWEARS
    return pace, swears


def set_setting(conn: sqlite3.Connection, chat_id: int, key: str, value: str) -> bool:
    column = {"pace": "pace", "mat": "swear_level"}.get(key)
    allowed = PACES if key == "pace" else SWEAR_LEVELS
    if not column or value not in allowed:
        return False
    conn.execute(
        f"INSERT INTO chats (chat_id, {column}) VALUES (?, ?) ON CONFLICT (chat_id) DO UPDATE SET {column} = excluded.{column}",
        (chat_id, value),
    )
    return True


def scale_of(conn: sqlite3.Connection, chat_id: int) -> float:
    return PACES[chat_settings(conn, chat_id)[0]][1]


def settings_view(conn: sqlite3.Connection, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    pace, swears = chat_settings(conn, chat_id)
    scale = PACES[pace][1]
    ranks = " · ".join(f"{title} {scaled(need, scale)}" for need, _, title in RANKS[1:])
    levels = SWEAR_LEVELS[swears][1]
    lines = [
        "⚙️ Настройки",
        "",
        f"🥷 Скорость рангов: {PACES[pace][0]}",
        f"{ranks} · Хокаге от {scaled(HOKAGE_MIN, scale)}",
        "",
        f"🤬 Реплики про маты: {SWEAR_LEVELS[swears][0]}",
        f"на {', '.join(map(str, levels))} матах за день" if levels else "бот молчит, но маты считает",
        "",
        "Менять могут админы группы.",
    ]

    def row(key: str, options: dict, current: str) -> list[InlineKeyboardButton]:
        return [
            InlineKeyboardButton(("✅ " if value == current else "") + label, callback_data=f"s:{key}:{value}")
            for value, (label, _) in options.items()
        ]

    markup = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🥷 Скорость рангов:", callback_data="s:noop")],
            row("pace", PACES, pace),
            [InlineKeyboardButton("🤬 Реплики про маты:", callback_data="s:noop")],
            row("mat", SWEAR_LEVELS, swears),
        ]
    )
    return "\n".join(lines), markup


# --- counting ----------------------------------------------------------------


def record_message(
    conn: sqlite3.Connection,
    chat_id: int,
    user_id: int,
    name: str,
    swears: int,
    now: dt.datetime,
    words: list[str] = (),
    username: str | None = None,
) -> list[str]:
    """Count one message; return announcements (HTML) it triggers: a new rank, a new Hokage, a swear milestone.

    words: the swear words themselves, for "most frequent swears"; nothing else of the text is kept.
    """
    store_swear_words(conn, chat_id, user_id, words)
    day, week = now.date().isoformat(), week_key(now.date())
    row = conn.execute("SELECT messages FROM members WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    before = row[0] if row else 0
    conn.execute(
        """INSERT INTO members (chat_id, user_id, name, messages, swears, username) VALUES (?, ?, ?, 1, ?, ?)
           ON CONFLICT (chat_id, user_id) DO UPDATE SET
             name = excluded.name, username = excluded.username, messages = messages + 1, swears = swears + excluded.swears""",
        (chat_id, user_id, name, swears, username),
    )
    conn.execute(
        """INSERT INTO weekly (chat_id, user_id, week, messages, swears) VALUES (?, ?, ?, 1, ?)
           ON CONFLICT (chat_id, user_id, week) DO UPDATE SET messages = messages + 1, swears = swears + excluded.swears""",
        (chat_id, user_id, week, swears),
    )
    after = before + 1
    out = []
    pace, swear_level = chat_settings(conn, chat_id)
    scale = PACES[pace][1]

    if rank_for(after, scale) != rank_for(before, scale):
        emoji, title = rank_for(after, scale)
        out.append(
            f"🎉 {esc(name)} теперь {emoji} {title}! ({after} {plural(after, 'сообщение', 'сообщения', 'сообщений')})"
        )

    today_before = conn.execute(
        "SELECT swears FROM daily WHERE chat_id = ? AND user_id = ? AND day = ?", (chat_id, user_id, day)
    ).fetchone()
    today_before = today_before[0] if today_before else 0
    conn.execute(
        """INSERT INTO daily (chat_id, user_id, day, swears, messages) VALUES (?, ?, ?, ?, 1)
           ON CONFLICT (chat_id, user_id, day) DO UPDATE SET swears = swears + excluded.swears, messages = messages + 1""",
        (chat_id, user_id, day, swears),
    )
    if swears:
        for milestone in SWEAR_LEVELS[swear_level][1]:
            if today_before < milestone <= today_before + swears:
                out.append(SWEAR_DAY_MILESTONES[milestone].format(name=esc(name)))

    if after >= scaled(HOKAGE_MIN, scale):
        chat = conn.execute("SELECT hokage_id FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        current = chat[0] if chat else None
        if current != user_id:
            holder = conn.execute(
                "SELECT name, messages FROM members WHERE chat_id = ? AND user_id = ?", (chat_id, current)
            ).fetchone()
            if not holder or after > holder[1]:
                conn.execute(
                    "INSERT INTO chats (chat_id, hokage_id) VALUES (?, ?) ON CONFLICT (chat_id) DO UPDATE SET hokage_id = excluded.hokage_id",
                    (chat_id, user_id),
                )
                text = f"👒 Новый Хокаге чата: {esc(name)}!"
                if holder:
                    text += f" Предыдущий Хокаге: {esc(holder[0])}."
                out.append(text)
    return out


def store_swear_words(conn: sqlite3.Connection, chat_id: int, user_id: int, words: list[str]) -> None:
    """Count the words for "most frequent swears", within limits: made-up words must not grow the database forever."""
    distinct: set[str] = set()
    for word in words:
        if len(word) > MAX_WORD_LEN or (word not in distinct and len(distinct) >= MAX_WORDS_PER_MESSAGE):
            continue
        distinct.add(word)
        key = (chat_id, user_id, word)
        if conn.execute(
            "UPDATE swear_words SET count = count + 1 WHERE chat_id = ? AND user_id = ? AND word = ?", key
        ).rowcount:
            continue
        known = conn.execute(
            "SELECT COUNT(*) FROM swear_words WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        ).fetchone()[0]
        if known < MAX_WORDS_PER_MEMBER:
            conn.execute("INSERT INTO swear_words (chat_id, user_id, word, count) VALUES (?, ?, ?, 1)", key)


def title_of(conn: sqlite3.Connection, chat_id: int, user_id: int, messages: int) -> tuple[str, str]:
    row = conn.execute("SELECT hokage_id FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
    if row and row[0] == user_id:
        return HOKAGE
    return rank_for(messages, scale_of(conn, chat_id))


def stats_text(conn: sqlite3.Connection, chat_id: int, user_id: int, today: dt.date) -> str:
    row = conn.execute(
        "SELECT name, messages, swears FROM members WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
    ).fetchone()
    if not row:
        return "Пока ни одного сообщения не насчитал. Пишите в чат, и ранг пойдёт вверх 🥷"
    name, messages, swears = row
    emoji, title = title_of(conn, chat_id, user_id, messages)
    total = conn.execute("SELECT COUNT(*) FROM members WHERE chat_id = ?", (chat_id,)).fetchone()[0]
    place = (
        conn.execute("SELECT COUNT(*) FROM members WHERE chat_id = ? AND messages > ?", (chat_id, messages)).fetchone()[
            0
        ]
        + 1
    )
    swear_place = (
        conn.execute("SELECT COUNT(*) FROM members WHERE chat_id = ? AND swears > ?", (chat_id, swears)).fetchone()[0]
        + 1
    )
    week = conn.execute(
        "SELECT messages, swears FROM weekly WHERE chat_id = ? AND user_id = ? AND week = ?",
        (chat_id, user_id, week_key(today)),
    ).fetchone() or (0, 0)
    day = conn.execute(
        "SELECT messages, swears FROM daily WHERE chat_id = ? AND user_id = ? AND day = ?",
        (chat_id, user_id, today.isoformat()),
    ).fetchone() or (0, 0)

    lines = [f"{emoji} {esc(name)} — {title}"]
    nxt = next_rank(messages, scale_of(conn, chat_id))
    if nxt:
        lines.append(f"⬆️ До ранга {nxt[0]}: ещё {nxt[1]}")
    lines += [
        "",
        f"💬 Сообщений: {messages}",
        f"сегодня {day[0]} · за неделю {week[0]}",
        f"🏆 Место по сообщениям: {place} из {total}",
        "",
        f"🤬 Матов: {swears}",
        f"сегодня {day[1]} · за неделю {week[1]}",
    ]
    if swears:
        lines.append(f"🥇 Место по матам: {swear_place} из {total}")
        favourite = top_swears(conn, chat_id, user_id, limit=1)
        if favourite:
            lines.append(f"❤️ Любимый: «{esc(favourite[0][0])}» ({favourite[0][1]})")
        every = max(1, round(messages / swears))
        lines.append(
            "📈 Мат почти в каждом сообщении" if every == 1 else f"📈 Мат примерно в каждом {every}-м сообщении"
        )
    else:
        lines.append("😇 Ни одного мата — святой шиноби")
    return "\n".join(lines)


def top_text(conn: sqlite3.Connection, chat_id: int) -> str:
    rows = conn.execute(
        "SELECT user_id, name, messages, swears FROM members WHERE chat_id = ? ORDER BY messages DESC, name LIMIT 15",
        (chat_id,),
    ).fetchall()
    if not rows:
        return "Пока пусто: я считаю сообщения с момента, как меня добавили."
    lines = ["🏯 Рейтинг чата", "💬 сообщения · 🤬 маты", ""]
    for i, (user_id, name, messages, swears) in enumerate(rows, 1):
        emoji, title = title_of(conn, chat_id, user_id, messages)
        lines.append(f"{i}. {emoji} {esc(name)} — 💬 {messages} · 🤬 {swears}")
    lines += ["", "Подробно про себя — /stats, рейтинг по матам — /mat"]
    return "\n".join(lines)


def top_swears(
    conn: sqlite3.Connection, chat_id: int, user_id: int | None = None, limit: int = 10
) -> list[tuple[str, int]]:
    """The most frequent swear words in a chat, or of one member."""
    if user_id is None:
        query, params = "SELECT word, SUM(count) c FROM swear_words WHERE chat_id = ? GROUP BY word", (chat_id,)
    else:
        query, params = "SELECT word, count c FROM swear_words WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
    return conn.execute(f"{query} ORDER BY c DESC, word LIMIT ?", (*params, limit)).fetchall()


def most_frequent_text(conn: sqlite3.Connection, chat_id: int, limit: int = 10) -> list[str]:
    words = top_swears(conn, chat_id, limit=limit)
    if not words:
        return []
    return ["", "🔝 Самые частые:"] + [f"{i}. {esc(w)} — {c}" for i, (w, c) in enumerate(words, 1)]


def chat_text(conn: sqlite3.Connection, chat_id: int, today: dt.date) -> str:
    """The whole group at a glance."""
    members, messages, swears = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(messages), 0), COALESCE(SUM(swears), 0) FROM members WHERE chat_id = ?",
        (chat_id,),
    ).fetchone()
    if not members:
        return "Пока пусто: я считаю сообщения с момента, как меня добавили."
    day_msgs, day_swears = conn.execute(
        "SELECT COALESCE(SUM(messages), 0), COALESCE(SUM(swears), 0) FROM daily WHERE chat_id = ? AND day = ?",
        (chat_id, today.isoformat()),
    ).fetchone()
    week_msgs, week_swears = conn.execute(
        "SELECT COALESCE(SUM(messages), 0), COALESCE(SUM(swears), 0) FROM weekly WHERE chat_id = ? AND week = ?",
        (chat_id, week_key(today)),
    ).fetchone()
    since = conn.execute("SELECT MIN(day) FROM daily WHERE chat_id = ?", (chat_id,)).fetchone()[0]

    def leader(query: str, params: tuple) -> str | None:
        row = conn.execute(query, params).fetchone()
        return f"{esc(row[0])} ({row[1]})" if row and row[1] else None

    join = "JOIN members m ON m.chat_id = x.chat_id AND m.user_id = x.user_id"
    lines = ["📊 Статистика чата", ""]
    if since:
        start = dt.date.fromisoformat(since)
        lines.append(f"🗓 Считаю с {start.day} {MONTHS[start.month - 1]}, участников: {members}")
    lines += [
        f"💬 Сообщений: {messages} · сегодня {day_msgs} · за неделю {week_msgs}",
        f"🤬 Матов: {swears} · сегодня {day_swears} · за неделю {week_swears}",
    ]
    if messages and swears:
        lines.append(f"📈 Мат примерно в каждом {max(1, round(messages / swears))}-м сообщении")
    lines.append("")
    for label, query, params in [
        (
            "🗣 Болтун дня",
            f"SELECT m.name, x.messages FROM daily x {join} WHERE x.chat_id = ? AND x.day = ? ORDER BY x.messages DESC",
            (chat_id, today.isoformat()),
        ),
        (
            "🗣 Болтун недели",
            f"SELECT m.name, x.messages FROM weekly x {join} WHERE x.chat_id = ? AND x.week = ? ORDER BY x.messages DESC",
            (chat_id, week_key(today)),
        ),
        (
            "🤬 Сквернослов дня",
            f"SELECT m.name, x.swears FROM daily x {join} WHERE x.chat_id = ? AND x.day = ? ORDER BY x.swears DESC",
            (chat_id, today.isoformat()),
        ),
        (
            "🤬 Сквернослов недели",
            f"SELECT m.name, x.swears FROM weekly x {join} WHERE x.chat_id = ? AND x.week = ? ORDER BY x.swears DESC",
            (chat_id, week_key(today)),
        ),
        (
            "👒 Хокаге",
            "SELECT m.name, m.messages FROM chats c JOIN members m ON m.chat_id = c.chat_id AND m.user_id = c.hokage_id WHERE c.chat_id = ?",
            (chat_id,),
        ),
    ]:
        who = leader(query, params)
        if who:
            lines.append(f"{label}: {who}")
    lines += most_frequent_text(conn, chat_id, limit=5)
    lines += ["", "По людям — /top, по матам — /mat, про себя — /stats"]
    return "\n".join(lines)


def mat_text(conn: sqlite3.Connection, chat_id: int, today: dt.date) -> str:
    week = conn.execute(
        """SELECT m.name, w.swears FROM weekly w JOIN members m ON m.chat_id = w.chat_id AND m.user_id = w.user_id
           WHERE w.chat_id = ? AND w.week = ? AND w.swears > 0 ORDER BY w.swears DESC, m.name LIMIT 10""",
        (chat_id, week_key(today)),
    ).fetchall()
    total = conn.execute(
        "SELECT name, swears FROM members WHERE chat_id = ? AND swears > 0 ORDER BY swears DESC, name LIMIT 10",
        (chat_id,),
    ).fetchall()
    if not total:
        return "🤬 Матометр: пока ни одного мата. Подозрительно культурный чат 😇"
    lines = ["🤬 Матометр", "", "За неделю:"]
    lines += [f"{i}. {esc(n)} — {s}" for i, (n, s) in enumerate(week, 1)] or ["никто 😇"]
    lines += ["", "За всё время:"]
    lines += [f"{i}. {esc(n)} — {s}" for i, (n, s) in enumerate(total, 1)]
    lines += most_frequent_text(conn, chat_id)
    return "\n".join(lines)


def weekly_report(conn: sqlite3.Connection, chat_id: int, week: str) -> str | None:
    rows = conn.execute(
        """SELECT m.name, w.messages, w.swears FROM weekly w JOIN members m ON m.chat_id = w.chat_id AND m.user_id = w.user_id
           WHERE w.chat_id = ? AND w.week = ? ORDER BY w.messages DESC, m.name""",
        (chat_id, week),
    ).fetchall()
    if not rows:
        return None
    medals = ["🥇", "🥈", "🥉"]
    lines = ["📊 Итоги недели", "", "💬 Самые разговорчивые:"]
    lines += [f"{medals[i]} {esc(n)} — {m}" for i, (n, m, _) in enumerate(rows[:3])]
    swearer = max(rows, key=lambda r: r[2])
    if swearer[2]:
        lines += [
            "",
            f"🤬 Сквернослов недели: {esc(swearer[0])} — {swearer[2]} {plural(swearer[2], 'мат', 'мата', 'матов')}",
        ]
    saints = [esc(n) for n, _, s in rows if s == 0]
    if saints:
        lines.append(f"😇 Ни одного мата: {', '.join(saints)}")
    chat = conn.execute(
        "SELECT m.name, m.messages FROM chats c JOIN members m ON m.chat_id = c.chat_id AND m.user_id = c.hokage_id WHERE c.chat_id = ?",
        (chat_id,),
    ).fetchone()
    if chat:
        lines += [
            "",
            f"👒 Хокаге чата: {esc(chat[0])} ({chat[1]} {plural(chat[1], 'сообщение', 'сообщения', 'сообщений')})",
        ]
    return "\n".join(lines)


def due_reports(conn: sqlite3.Connection, now: dt.datetime) -> list[tuple[int, str]]:
    """Weekly results for every chat, once, on Sunday from 20:00."""
    if now.weekday() != REPORT_WEEKDAY or now.strftime("%H:%M") < REPORT_AT:
        return []
    week = week_key(now.date())
    out = []
    for (chat_id,) in conn.execute(
        "SELECT DISTINCT w.chat_id FROM weekly w LEFT JOIN chats c ON c.chat_id = w.chat_id "
        "WHERE w.week = ? AND (c.report_week IS NULL OR c.report_week != ?)",
        (week, week),
    ).fetchall():
        text = weekly_report(conn, chat_id, week)
        if text:
            out.append((chat_id, text))
    return out


def mark_reported(conn: sqlite3.Connection, chat_id: int, week: str) -> None:
    conn.execute(
        "INSERT INTO chats (chat_id, report_week) VALUES (?, ?) ON CONFLICT (chat_id) DO UPDATE SET report_week = excluded.report_week",
        (chat_id, week),
    )


# --- handlers ----------------------------------------------------------------


def actor(update: Update) -> tuple[int, str] | None:
    """Who wrote the message: a person, a channel, or the group's anonymous admins (counted as one)."""
    message, chat = update.effective_message, update.effective_chat
    if message.sender_chat:
        if message.sender_chat.id == chat.id:
            return chat.id, "🕶 Анонимный админ"
        return message.sender_chat.id, message.sender_chat.title or "Канал"
    user = message.from_user
    if user and not user.is_bot:
        return user.id, user.full_name
    return None


def chat_allowed(chat_id: int) -> bool:
    return not ALLOWED_CHATS or chat_id in ALLOWED_CHATS


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    who = actor(update)
    if not who:
        return
    message, chat = update.effective_message, update.effective_chat
    if not chat_allowed(chat.id):
        with contextlib.suppress(TelegramError):
            await context.bot.leave_chat(chat.id)
        return
    words = swear_words(message.text) + swear_words(message.caption)
    username = message.from_user.username if message.from_user and not message.sender_chat else None
    with db() as conn:
        remember_chat(conn, chat.id, chat.title)
        announcements = record_message(conn, chat.id, who[0], who[1], len(words), dt.datetime.now(TZ), words, username)
    for text in announcements:
        with contextlib.suppress(TelegramError):
            await context.bot.send_message(chat.id, text, parse_mode=ParseMode.HTML)


def find_members(conn: sqlite3.Connection, chat_id: int, query: str) -> list[tuple[int, str]]:
    """Members by @username (exact) or by a part of their name."""
    query = query.strip()
    rows = conn.execute(
        "SELECT user_id, name, username FROM members WHERE chat_id = ? ORDER BY messages DESC", (chat_id,)
    ).fetchall()
    if query.startswith("@"):
        handle = query[1:].lower()
        return [(u, n) for u, n, username in rows if username and username.lower() == handle]
    needle = query.casefold()
    exact = [(u, n) for u, n, _ in rows if n and n.casefold() == needle]
    return exact or [(u, n) for u, n, _ in rows if n and needle in n.casefold()]


def is_group(update: Update) -> bool:
    return update.effective_chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


async def reply(update: Update, text: str, **kwargs) -> None:
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, **kwargs)


_command_times: dict[tuple[int, int], list[float]] = {}


def command_allowed(chat_id: int, sender_id: int, now: float | None = None) -> bool:
    """At most COMMAND_LIMIT commands per sender per chat in COMMAND_WINDOW seconds."""
    now = time.monotonic() if now is None else now
    if len(_command_times) > 10_000:  # forget senders who have been quiet for a while
        for key in [k for k, times in _command_times.items() if now - times[-1] >= COMMAND_WINDOW]:
            del _command_times[key]
    recent = [t for t in _command_times.get((chat_id, sender_id), ()) if now - t < COMMAND_WINDOW]
    allowed = len(recent) < COMMAND_LIMIT
    if allowed:
        recent.append(now)
    _command_times[(chat_id, sender_id)] = recent or [now]
    return allowed


def throttled(handler):
    """Commands over the limit are ignored silently, so one member can't make the bot flood the chat."""

    @functools.wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        sender = message.sender_chat or message.from_user
        if command_allowed(update.effective_chat.id, sender.id if sender else 0):
            await handler(update, context)

    return wrapper


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        add = InlineKeyboardMarkup(
            [[InlineKeyboardButton("➕ Добавить в группу", url=f"https://t.me/{context.bot.username}?startgroup=add")]]
        )
        await reply(update, PRIVATE_HELP, reply_markup=add)
        return
    if context.args:
        return  # "/start add" from the add-to-group link; the welcome is sent on joining
    await reply(update, WELCOME)


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await reply(update, PRIVATE_HELP)
        return
    message, chat = update.effective_message, update.effective_chat
    who = actor(update)
    original = message.reply_to_message
    if original and original.sender_chat:
        who = (chat.id if original.sender_chat.id == chat.id else original.sender_chat.id, "")
    elif original and original.from_user and not original.from_user.is_bot:
        who = (original.from_user.id, "")
    picked = next((e.user for e in (message.entities or ()) if e.type == "text_mention" and e.user), None)
    if picked:  # a name picked from the mention list, for people without a username
        who = (picked.id, "")
    elif context.args:
        query = " ".join(context.args)[:MAX_QUERY_LEN]
        with db() as conn:
            found = find_members(conn, chat.id, query)
        if not found:
            await reply(update, f"Не нашёл «{esc(query)}». Я знаю только тех, кто писал в чат после моего добавления.")
            return
        if len(found) > 1:
            names = ", ".join(esc(n) for _, n in found[:10])
            await reply(update, f"Нашёл нескольких: {names}. Уточните имя.")
            return
        who = found[0]
    if not who:
        return
    with db() as conn:
        text = stats_text(conn, chat.id, who[0], dt.datetime.now(TZ).date())
    await reply(update, text)


async def chat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await reply(update, PRIVATE_HELP)
        return
    with db() as conn:
        text = chat_text(conn, update.effective_chat.id, dt.datetime.now(TZ).date())
    await reply(update, text)


async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await reply(update, PRIVATE_HELP)
        return
    with db() as conn:
        text = top_text(conn, update.effective_chat.id)
    await reply(update, text)


async def mat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await reply(update, PRIVATE_HELP)
        return
    with db() as conn:
        text = mat_text(conn, update.effective_chat.id, dt.datetime.now(TZ).date())
    await reply(update, text)


async def settings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await reply(update, PRIVATE_HELP)
        return
    with db() as conn:
        text, markup = settings_view(conn, update.effective_chat.id)
    await reply(update, text, reply_markup=markup)


FORGET_ASK = "🗑 Удалить всю вашу статистику в этом чате (сообщения, маты, ранг)? Это необратимо."
FORGET_DONE = "🗑 Статистика удалена. Новые сообщения я снова начну считать с нуля."
FORGET_ANONYMOUS = "Удалить можно только свою статистику, а когда вы пишете анонимно, я не вижу, кто вы."
FORGET_NOT_YOURS = "Эта кнопка не для вас: свою статистику удаляют через /forget."


async def forget_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_group(update):
        await reply(update, PRIVATE_HELP)
        return
    message = update.effective_message
    user = message.from_user
    if message.sender_chat or not user or user.is_bot:
        await reply(update, FORGET_ANONYMOUS)
        return
    button = InlineKeyboardButton("🗑 Да, удалить", callback_data=f"f:{user.id}")
    await reply(update, FORGET_ASK, reply_markup=InlineKeyboardMarkup([[button]]))


async def forget_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query.message or query.data != f"f:{query.from_user.id}":  # only the member who asked can confirm
        await query.answer(FORGET_NOT_YOURS, show_alert=True)
        return
    with db() as conn:
        forget_member(conn, query.message.chat.id, query.from_user.id)
    await query.answer("Удалил ✅")
    with contextlib.suppress(TelegramError):
        await query.edit_message_text(FORGET_DONE)


NOT_ADMIN = (
    "Менять настройки могут только админы группы.\n\n"
    "Если вы админ и пишете анонимно, Telegram скрывает это от меня: "
    "сделайте меня админом группы (права можно не давать)."
)


async def is_admin(bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramError:
        return False
    return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)


async def settings_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 3:
        await query.answer()
        return
    _, key, value = parts
    if not query.message:
        await query.answer()
        return
    chat_id = query.message.chat.id
    if not await is_admin(context.bot, chat_id, query.from_user.id):
        await query.answer(NOT_ADMIN, show_alert=True)
        return
    with db() as conn:
        changed = set_setting(conn, chat_id, key, value)
        text, markup = settings_view(conn, chat_id)
    await query.answer("Сохранил ✅" if changed else None)
    if changed:
        with contextlib.suppress(TelegramError):  # "message is not modified" when the same option is tapped again
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def membership(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    change = update.my_chat_member
    chat = change.chat
    if chat.type == ChatType.PRIVATE:
        return
    gone = (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
    joined = change.old_chat_member.status in gone and change.new_chat_member.status not in gone
    is_admin_now = change.new_chat_member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    if change.new_chat_member.status in gone:
        with db() as conn:  # the stats stay for RETENTION_DAYS in case the bot is added back
            mark_left(conn, chat.id, dt.datetime.now(TZ).date())
        return
    if not chat_allowed(chat.id):
        with contextlib.suppress(TelegramError):
            await context.bot.leave_chat(chat.id)
        return
    with db() as conn:
        remember_chat(conn, chat.id, chat.title)
    if joined:
        me = await context.bot.get_me()
        text = WELCOME + ("" if is_admin_now or me.can_read_all_group_messages else CANT_READ)
        await context.bot.send_message(chat.id, text)
    elif is_admin_now and change.old_chat_member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
        await context.bot.send_message(chat.id, "👀 Теперь я вижу сообщения и начинаю считать. Удачи, шиноби!")


async def migrate_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message.migrate_to_chat_id:
        old, new = message.chat_id, message.migrate_to_chat_id
    else:
        old, new = message.migrate_from_chat_id, message.chat_id
    with db() as conn:
        move_chat(conn, old, new)


async def tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = dt.datetime.now(TZ)
    with db() as conn:
        purge_left_chats(conn, now.date())
        reports = due_reports(conn, now)
    for chat_id, text in reports:
        with contextlib.suppress(TelegramError):
            await context.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
        with db() as conn:  # marked even on failure, so a chat that removed the bot isn't retried all evening
            mark_reported(conn, chat_id, week_key(now.date()))


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands(GROUP_COMMANDS, scope=BotCommandScopeAllGroupChats())
    await app.bot.set_my_commands([BotCommand("start", "Что я умею")], scope=BotCommandScopeAllPrivateChats())


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log a failed update by its ids only: the update itself holds message texts and names."""
    chat = getattr(update, "effective_chat", None)
    log.error(
        "Error handling update %s in chat %s",
        getattr(update, "update_id", None),
        getattr(chat, "id", None),
        exc_info=context.error,
    )
    sentry_sdk.capture_exception(context.error)  # sentry-sdk 3 makes no events from error logs by default


_TOKEN_IN_URL = re.compile(r"bot\d+:[\w-]+")


def scrub(value, token: str = ""):
    """The same value with the bot token cut out of every string in it."""
    if isinstance(value, str):
        if token:
            value = value.replace(token, "[token]")
        return _TOKEN_IN_URL.sub("bot[token]", value)
    if isinstance(value, dict):
        return {k: scrub(v, token) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v, token) for v in value]
    return value


def scrub_event(event, hint=None):
    """Sentry before_send / before_breadcrumb: no bot token leaves the process, wherever it hides."""
    return scrub(event, os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())


def init_sentry(**options) -> bool:
    """Error reporting is on only when SENTRY_DSN is set; on_error and uncaught exceptions reach Sentry.

    The bot token is in every Bot API URL (api.telegram.org/bot<TOKEN>/...), so httpx is not instrumented at all,
    and stack frame variables (updates with message texts and names) and user info are not collected.
    """
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        disabled_integrations=[HttpxIntegration],
        data_collection={"user_info": False, "stack_frame_variables": False, "http_bodies": []},
        before_send=scrub_event,
        before_breadcrumb=scrub_event,
        **options,
    )
    return True


def main() -> None:
    init_sentry()
    connect().close()
    app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).post_init(post_init).build()
    app.add_handler(CommandHandler(["start", "help"], throttled(help_cmd)))
    app.add_handler(CommandHandler("stats", throttled(stats_cmd)))
    app.add_handler(CommandHandler("top", throttled(top_cmd)))
    app.add_handler(CommandHandler("mat", throttled(mat_cmd)))
    app.add_handler(CommandHandler("chat", throttled(chat_cmd)))
    app.add_handler(CommandHandler("settings", throttled(settings_cmd)))
    app.add_handler(CommandHandler("forget", throttled(forget_cmd)))
    app.add_handler(CallbackQueryHandler(settings_button, pattern=r"^s:"))
    app.add_handler(CallbackQueryHandler(forget_button, pattern=r"^f:"))
    app.add_handler(ChatMemberHandler(membership, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.StatusUpdate.MIGRATE, migrate_chat))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.COMMAND & ~filters.StatusUpdate.ALL, on_message))
    app.add_error_handler(on_error)
    app.job_queue.run_repeating(tick, interval=60, first=5)
    app.run_polling(allowed_updates=["message", "callback_query", "my_chat_member"])


if __name__ == "__main__":
    main()
