"""Shinobi: chat stats for a friends' group.

Ninja ranks for activity, a swear meter and weekly results.
Only counters are stored, never message texts.
"""

import contextlib
import datetime as dt
import html
import logging
import os
import re
import sqlite3
from zoneinfo import ZoneInfo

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
    10: "🧼 {name}, уже 10 матов за сегодня. Мыло принести?",
    25: "🤬 {name}: 25 матов за день. Хокаге смотрит на тебя с осуждением.",
    50: "🔥 {name}, 50 матов за день! Это уже запретная техника.",
    100: "☠️ {name}: 100 матов за день. Легенда. Записываем в свиток.",
}


WELCOME = (
    "🥷 Привет, деревня! Теперь я веду статистику чата:\n\n"
    "• Ранги за активность: 🥚 Академия → 🥷 Генин (50) → ⚔️ Чунин (300) → 🎖 Джонин (1000) → 🎭 АНБУ (3000). "
    "Самый активный в чате — 👒 Хокаге.\n"
    "• Матометр: считаю маты, по воскресеньям в 20:00 подвожу итоги недели.\n\n"
    "Команды: /stats — моя статистика (ответом на сообщение — чужая), /top — рейтинг, /mat — матометр.\n\n"
    "🔒 Тексты сообщений я не храню, только счётчики. Считаю с этого момента: историю чата я не вижу."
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
    BotCommand("stats", "Моя статистика"),
    BotCommand("top", "Рейтинг чата"),
    BotCommand("mat", "Матометр"),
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


def count_swears(text: str | None) -> int:
    if not text:
        return 0
    words = _WORD.findall(text.lower().replace("ё", "е"))
    return sum(1 for w in words if any(rule.fullmatch(w) for rule in SWEAR_RULES))


# --- ranks -------------------------------------------------------------------


def rank_for(messages: int) -> tuple[str, str]:
    emoji, title = RANKS[0][1:]
    for need, e, t in RANKS:
        if messages >= need:
            emoji, title = e, t
    return emoji, title


def next_rank(messages: int) -> tuple[str, int] | None:
    """(title of the next rank, messages still needed), or None at the top."""
    for need, emoji, title in RANKS:
        if messages < need:
            return f"{emoji} {title}", need - messages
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


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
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
            swears INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, day)
        );
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY, title TEXT, hokage_id INTEGER, report_week TEXT
        );
        """
    )
    return conn


@contextlib.contextmanager
def db():
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def remember_chat(conn: sqlite3.Connection, chat_id: int, title: str | None) -> None:
    conn.execute(
        "INSERT INTO chats (chat_id, title) VALUES (?, ?) ON CONFLICT (chat_id) DO UPDATE SET title = excluded.title",
        (chat_id, title),
    )


# --- counting ----------------------------------------------------------------


def record_message(conn: sqlite3.Connection, chat_id: int, user_id: int, name: str, swears: int, now: dt.datetime) -> list[str]:
    """Count one message; return announcements (HTML) it triggers: a new rank, a new Hokage, a swear milestone."""
    day, week = now.date().isoformat(), week_key(now.date())
    row = conn.execute("SELECT messages FROM members WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    before = row[0] if row else 0
    conn.execute(
        """INSERT INTO members (chat_id, user_id, name, messages, swears) VALUES (?, ?, ?, 1, ?)
           ON CONFLICT (chat_id, user_id) DO UPDATE SET
             name = excluded.name, messages = messages + 1, swears = swears + excluded.swears""",
        (chat_id, user_id, name, swears),
    )
    conn.execute(
        """INSERT INTO weekly (chat_id, user_id, week, messages, swears) VALUES (?, ?, ?, 1, ?)
           ON CONFLICT (chat_id, user_id, week) DO UPDATE SET messages = messages + 1, swears = swears + excluded.swears""",
        (chat_id, user_id, week, swears),
    )
    after = before + 1
    out = []

    if rank_for(after) != rank_for(before):
        emoji, title = rank_for(after)
        out.append(f"🎉 {esc(name)} теперь {emoji} {title}! ({after} {plural(after, 'сообщение', 'сообщения', 'сообщений')})")

    if swears:
        today_before = conn.execute(
            "SELECT swears FROM daily WHERE chat_id = ? AND user_id = ? AND day = ?", (chat_id, user_id, day)
        ).fetchone()
        today_before = today_before[0] if today_before else 0
        conn.execute(
            """INSERT INTO daily (chat_id, user_id, day, swears) VALUES (?, ?, ?, ?)
               ON CONFLICT (chat_id, user_id, day) DO UPDATE SET swears = swears + excluded.swears""",
            (chat_id, user_id, day, swears),
        )
        for milestone, text in SWEAR_DAY_MILESTONES.items():
            if today_before < milestone <= today_before + swears:
                out.append(text.format(name=esc(name)))

    if after >= HOKAGE_MIN:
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
                text = f"👒 Новый Хокаге деревни: {esc(name)}!"
                if holder:
                    text += f" Предыдущий Хокаге: {esc(holder[0])}."
                out.append(text)
    return out


def title_of(conn: sqlite3.Connection, chat_id: int, user_id: int, messages: int) -> tuple[str, str]:
    row = conn.execute("SELECT hokage_id FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
    if row and row[0] == user_id:
        return HOKAGE
    return rank_for(messages)


def stats_text(conn: sqlite3.Connection, chat_id: int, user_id: int, today: dt.date) -> str:
    row = conn.execute("SELECT name, messages, swears FROM members WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    if not row:
        return "Пока ни одного сообщения не насчитал. Пишите в чат, и ранг пойдёт вверх 🥷"
    name, messages, swears = row
    emoji, title = title_of(conn, chat_id, user_id, messages)
    place = conn.execute("SELECT COUNT(*) FROM members WHERE chat_id = ? AND messages > ?", (chat_id, messages)).fetchone()[0] + 1
    total = conn.execute("SELECT COUNT(*) FROM members WHERE chat_id = ?", (chat_id,)).fetchone()[0]
    week = conn.execute(
        "SELECT messages, swears FROM weekly WHERE chat_id = ? AND user_id = ? AND week = ?", (chat_id, user_id, week_key(today))
    ).fetchone() or (0, 0)
    lines = [f"{emoji} {esc(name)} — {title}", f"💬 Сообщений: {messages} (за неделю {week[0]})"]
    nxt = next_rank(messages)
    if nxt:
        lines.append(f"⬆️ До ранга {nxt[0]}: ещё {nxt[1]}")
    lines.append(f"🤬 Матов: {swears} (за неделю {week[1]})")
    lines.append(f"🏆 Место в чате: {place} из {total}")
    return "\n".join(lines)


def top_text(conn: sqlite3.Connection, chat_id: int) -> str:
    rows = conn.execute(
        "SELECT user_id, name, messages FROM members WHERE chat_id = ? ORDER BY messages DESC, name LIMIT 15", (chat_id,)
    ).fetchall()
    if not rows:
        return "Пока пусто: я считаю сообщения с момента, как меня добавили."
    lines = ["🏯 Рейтинг деревни\n"]
    for i, (user_id, name, messages) in enumerate(rows, 1):
        emoji, title = title_of(conn, chat_id, user_id, messages)
        lines.append(f"{i}. {emoji} {esc(name)} — {messages} · {title}")
    return "\n".join(lines)


def mat_text(conn: sqlite3.Connection, chat_id: int, today: dt.date) -> str:
    week = conn.execute(
        """SELECT m.name, w.swears FROM weekly w JOIN members m ON m.chat_id = w.chat_id AND m.user_id = w.user_id
           WHERE w.chat_id = ? AND w.week = ? AND w.swears > 0 ORDER BY w.swears DESC, m.name LIMIT 10""",
        (chat_id, week_key(today)),
    ).fetchall()
    total = conn.execute(
        "SELECT name, swears FROM members WHERE chat_id = ? AND swears > 0 ORDER BY swears DESC, name LIMIT 10", (chat_id,)
    ).fetchall()
    if not total:
        return "🤬 Матометр: пока ни одного мата. Подозрительно культурная деревня 😇"
    lines = ["🤬 Матометр", "", "За неделю:"]
    lines += [f"{i}. {esc(n)} — {s}" for i, (n, s) in enumerate(week, 1)] or ["никто 😇"]
    lines += ["", "За всё время:"]
    lines += [f"{i}. {esc(n)} — {s}" for i, (n, s) in enumerate(total, 1)]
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
        lines += ["", f"🤬 Сквернослов недели: {esc(swearer[0])} — {swearer[2]} {plural(swearer[2], 'мат', 'мата', 'матов')}"]
    saints = [esc(n) for n, _, s in rows if s == 0]
    if saints:
        lines.append(f"😇 Ни одного мата: {', '.join(saints)}")
    chat = conn.execute(
        "SELECT m.name, m.messages FROM chats c JOIN members m ON m.chat_id = c.chat_id AND m.user_id = c.hokage_id WHERE c.chat_id = ?",
        (chat_id,),
    ).fetchone()
    if chat:
        lines += ["", f"👒 Хокаге деревни: {esc(chat[0])} ({chat[1]} {plural(chat[1], 'сообщение', 'сообщения', 'сообщений')})"]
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


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    who = actor(update)
    if not who:
        return
    message, chat = update.effective_message, update.effective_chat
    swears = count_swears(message.text) + count_swears(message.caption)
    with db() as conn:
        remember_chat(conn, chat.id, chat.title)
        announcements = record_message(conn, chat.id, who[0], who[1], swears, dt.datetime.now(TZ))
    for text in announcements:
        with contextlib.suppress(TelegramError):
            await context.bot.send_message(chat.id, text, parse_mode=ParseMode.HTML)


def is_group(update: Update) -> bool:
    return update.effective_chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


async def reply(update: Update, text: str, **kwargs) -> None:
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, **kwargs)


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
    who = actor(update)
    original = update.effective_message.reply_to_message
    if original and original.from_user and not original.from_user.is_bot:
        who = (original.sender_chat.id, "") if original.sender_chat else (original.from_user.id, "")
    if not who:
        return
    with db() as conn:
        text = stats_text(conn, update.effective_chat.id, who[0], dt.datetime.now(TZ).date())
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


async def membership(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    change = update.my_chat_member
    chat = change.chat
    if chat.type == ChatType.PRIVATE:
        return
    gone = (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
    joined = change.old_chat_member.status in gone and change.new_chat_member.status not in gone
    is_admin_now = change.new_chat_member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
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
        for table in ("members", "weekly", "daily", "chats"):
            conn.execute(f"UPDATE OR IGNORE {table} SET chat_id = ? WHERE chat_id = ?", (new, old))


async def tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = dt.datetime.now(TZ)
    with db() as conn:
        reports = due_reports(conn, now)
    for chat_id, text in reports:
        with contextlib.suppress(TelegramError):
            await context.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
        with db() as conn:  # marked even on failure, so a chat that removed the bot isn't retried all evening
            mark_reported(conn, chat_id, week_key(now.date()))


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands(GROUP_COMMANDS, scope=BotCommandScopeAllGroupChats())
    await app.bot.set_my_commands([BotCommand("start", "Что я умею")], scope=BotCommandScopeAllPrivateChats())


def main() -> None:
    connect().close()
    app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).post_init(post_init).build()
    app.add_handler(CommandHandler(["start", "help"], help_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CommandHandler("mat", mat_cmd))
    app.add_handler(ChatMemberHandler(membership, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.StatusUpdate.MIGRATE, migrate_chat))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.COMMAND & ~filters.StatusUpdate.ALL, on_message))
    app.job_queue.run_repeating(tick, interval=60, first=5)
    app.run_polling(allowed_updates=["message", "my_chat_member"])


if __name__ == "__main__":
    main()
