"""Plain-assert tests: .venv/bin/python tests/test_bot.py"""

import datetime as dt
import os
import sys
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bot  # noqa: E402

TZ = bot.TZ
CHAT = -100500

# --- swears: real ones count, innocent look-alikes don't
swears = [
    "хуй",
    "нахуй",
    "похуй",
    "хуёво",
    "хуя",
    "охуеть",
    "пизда",
    "спиздил",
    "пиздец",
    "ебать",
    "заебал",
    "наебал",
    "выебываться",
    "отъебись",
    "уебок",
    "ебёт",
    "долбоёб",
    "бля",
    "блять",
    "блядь",
    "сука",
    "суки",
    "сукин",
    "мудак",
    "мудила",
    "пидор",
    "гандон",
    "залупа",
    "шлюха",
    "fuck",
    "blyat",
    "pizdec",
]
for word in swears:
    assert bot.count_swears(word) == 1, word
innocent = [
    "употреблять",
    "оскорблять",
    "страхуй",
    "себе",
    "небо",
    "хлеб",
    "учеба",
    "сукно",
    "мудрый",
    "пиджак",
    "худой",
    "хулиган",
    "хуже",
    "гребень",
    "колебаться",
    "ребенок",
    "оскорбление",
    "истребитель",
    "Себастьян",
    "потребовать",
    "застрахуй",
    "психует",
    "скребет",
    "погребать",
    "ребята",
    "дебаты",
    "амеба",
    "лебедь",
    "щебень",
    "бляшка",
]
for word in innocent:
    assert bot.count_swears(word) == 0, word
assert bot.count_swears("Бля, ну ты и мудак, Сука!") == 3
assert bot.count_swears("ЁБАНЫЙ стыд") == 1
assert bot.count_swears(None) == 0 and bot.count_swears("") == 0

# --- ranks
assert bot.rank_for(0) == ("🥚", "Академия") and bot.rank_for(49)[1] == "Академия"
assert bot.rank_for(50)[1] == "Генин" and bot.rank_for(300)[1] == "Чунин" and bot.rank_for(99999)[1] == "АНБУ"
assert bot.next_rank(10) == ("🥷 Генин", 40) and bot.next_rank(5000) is None
assert bot.plural(1, "мат", "мата", "матов") == "мат" and bot.plural(3, "мат", "мата", "матов") == "мата"
assert bot.plural(11, "мат", "мата", "матов") == "матов" and bot.plural(25, "мат", "мата", "матов") == "матов"

# --- counting
conn = bot.connect()
now = dt.datetime(2026, 12, 14, 12, 0, tzinfo=TZ)  # Monday
out = []
for _ in range(49):
    out += bot.record_message(conn, CHAT, 1, "Олег", 0, now)
assert out == []
out = bot.record_message(conn, CHAT, 1, "Олег", 0, now)
assert out == ["🎉 Олег теперь 🥷 Генин! (50 сообщений)"], out

# swear milestones fire once, also when one message jumps past them
out = bot.record_message(conn, CHAT, 2, "Дима", 9, now)
assert out == []
out = bot.record_message(conn, CHAT, 2, "Дима", 2, now)
assert len(out) == 1 and "10 матов" in out[0]
assert bot.record_message(conn, CHAT, 2, "Дима", 1, now) == []
assert conn.execute("SELECT swears FROM daily WHERE user_id = 2").fetchone() == (12,)
# a new day starts from zero
tomorrow = now + dt.timedelta(days=1)
assert bot.record_message(conn, CHAT, 2, "Дима", 9, tomorrow) == []

# Hokage: nobody below 100, then the most active, handed over when overtaken
for _ in range(49):
    out = bot.record_message(conn, CHAT, 1, "Олег", 0, now)
assert not any("Хокаге" in t for t in out)
out = bot.record_message(conn, CHAT, 1, "Олег", 0, now)  # 100th
assert out == ["👒 Новый Хокаге чата: Олег!"], out
assert bot.title_of(conn, CHAT, 1, 100) == bot.HOKAGE
for _ in range(96):  # Дима had 4, now 100: a tie doesn't take the title
    out = bot.record_message(conn, CHAT, 2, "Дима", 0, now)
assert not any("Хокаге" in t for t in out)
out = bot.record_message(conn, CHAT, 2, "Дима", 0, now)  # 101 > 100
assert "👒 Новый Хокаге чата: Дима! Предыдущий Хокаге: Олег." in out, out
assert bot.title_of(conn, CHAT, 1, 100) == ("🥷", "Генин")

# --- texts
stats = bot.stats_text(conn, CHAT, 1, now.date())
assert (
    "Олег — Генин" in stats
    and "Сообщений: 100\nсегодня 100 · за неделю 100" in stats
    and "До ранга ⚔️ Чунин: ещё 200" in stats
)
assert (
    "Место по сообщениям: 2 из 2" in stats
    and "Матов: 0" in stats
    and "святой" in stats
    and "Место по матам" not in stats
)
stats = bot.stats_text(conn, CHAT, 2, now.date())
assert "👒 Дима — Хокаге" in stats and "Место по сообщениям: 1 из 2" in stats
assert "Матов: 21\nсегодня 12 · за неделю 21" in stats and "Место по матам: 1 из 2" in stats
assert "Мат примерно в каждом 5-м сообщении" in stats, stats
assert "Пока ни одного" in bot.stats_text(conn, CHAT, 999, now.date())
top = bot.top_text(conn, CHAT)
assert (
    top.index("Дима") < top.index("Олег")
    and "1. 👒 Дима — 💬 101 · 🤬 21" in top
    and "2. 🥷 Олег — 💬 100 · 🤬 0" in top
)
mat = bot.mat_text(conn, CHAT, now.date())
week_part, total_part = mat.split("За всё время")
assert "1. Дима — 21" in week_part and "1. Дима — 21" in total_part
assert "культурный" in bot.mat_text(conn, -1, now.date())

# --- weekly report: Sunday from 20:00, once
sunday = dt.datetime(2026, 12, 20, 19, 59, tzinfo=TZ)
assert bot.due_reports(conn, sunday) == []
assert bot.due_reports(conn, now) == []  # Monday
sunday = sunday.replace(minute=0, hour=20)
reports = bot.due_reports(conn, sunday)
assert len(reports) == 1 and reports[0][0] == CHAT
text = reports[0][1]
assert "🥇 Дима — 101" in text and "🥈 Олег — 100" in text, text
assert "Сквернослов недели: Дима — 21 мат" in text and "Ни одного мата: Олег" in text and "Хокаге чата: Дима" in text
bot.mark_reported(conn, CHAT, bot.week_key(sunday.date()))
assert bot.due_reports(conn, sunday) == []
assert bot.weekly_report(conn, CHAT, "2000-W01") is None

# --- settings
G2 = -100777
assert bot.chat_settings(conn, G2) == ("normal", "normal")
text, markup = bot.settings_view(conn, G2)
assert "Генин 50 · Чунин 300 · Джонин 1000 · АНБУ 3000 · Хокаге от 100" in text and "на 10, 25, 50, 100 матах" in text
assert [b.text for b in markup.inline_keyboard[1]] == ["⚡ Быстро", "✅ 🚶 Обычно", "🐢 Медленно"]
assert not bot.set_setting(conn, G2, "pace", "warp") and not bot.set_setting(conn, G2, "nope", "fast")
assert bot.set_setting(conn, G2, "pace", "fast") and bot.set_setting(conn, G2, "mat", "off")
text, markup = bot.settings_view(conn, G2)
assert "Генин 25 · Чунин 150" in text and "Хокаге от 50" in text and "молчит" in text
assert markup.inline_keyboard[3][0].text == "✅ 🔇 Выкл"
# fast pace: Генин at 25 and Хокаге from 50; swear comments off
out = []
for _ in range(25):
    out += bot.record_message(conn, G2, 7, "Ами", 30, now)
assert out == ["🎉 Ами теперь 🥷 Генин! (25 сообщений)"], out
for _ in range(25):
    out = bot.record_message(conn, G2, 7, "Ами", 0, now)
assert "👒 Новый Хокаге чата: Ами!" in out
bot.set_setting(conn, G2, "mat", "often")
assert bot.record_message(conn, G2, 8, "Бота", 5, now) == ["🙊 Бота, уже 5 матов за сегодня. Разминаемся?"]
assert "До ранга 🥷 Генин: ещё 24" in bot.stats_text(conn, G2, 8, now.date())
# --- swear words, the whole chat, finding a member
assert bot.swear_words("Бля, ну ты и мудак, хлеб! БЛЯ") == ["бля", "мудак", "бля"]
G3 = -100888
day = dt.datetime(2026, 12, 15, 12, 0, tzinfo=TZ)  # Tuesday
bot.record_message(conn, G3, 1, "Олег Ли", 3, day, ["бля", "бля", "сука"], "Alega_l")
bot.record_message(conn, G3, 2, "Диана", 1, day, ["бля"], "diana_k63")
bot.record_message(conn, G3, 2, "Диана", 0, day, [], "diana_k63")
bot.record_message(conn, G3, 3, "Олеся", 0, day - dt.timedelta(days=1), [], None)
assert bot.top_swears(conn, G3) == [("бля", 3), ("сука", 1)]
assert bot.top_swears(conn, G3, 1, limit=1) == [("бля", 2)]
assert "❤️ Любимый: «бля» (2)" in bot.stats_text(conn, G3, 1, day.date())
mat = bot.mat_text(conn, G3, day.date())
assert "🔝 Самые частые:\n1. бля — 3\n2. сука — 1" in mat
chat = bot.chat_text(conn, G3, day.date())
assert "Считаю с 14 декабря, участников: 3" in chat
assert "Сообщений: 4 · сегодня 3 · за неделю 4" in chat and "Матов: 4 · сегодня 4 · за неделю 4" in chat
assert "Болтун дня: Диана (2)" in chat and "Сквернослов недели: Олег Ли (3)" in chat and "1. бля — 3" in chat
assert "Пока пусто" in bot.chat_text(conn, -5, day.date())
assert bot.find_members(conn, G3, "@alega_L") == [(1, "Олег Ли")]
assert bot.find_members(conn, G3, "@nobody") == []
assert bot.find_members(conn, G3, "диана") == [(2, "Диана")]
assert sorted(bot.find_members(conn, G3, "оле")) == [(1, "Олег Ли"), (3, "Олеся")]  # ambiguous
assert bot.find_members(conn, G3, "Олеся") == [(3, "Олеся")]

# /stats about someone else: by name, @username, reply (also to an anonymous admin's message)
import asyncio  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402

bot.DB_PATH = conn.execute("PRAGMA database_list").fetchone()[2]
conn.commit()


def stats_for(args=(), reply_to=None, entities=()):
    out = []

    async def reply_text(text, **kw):
        out.append(text)

    message = NS(
        sender_chat=None,
        from_user=NS(id=2, full_name="Диана", is_bot=False),
        reply_to_message=reply_to,
        entities=list(entities),
        reply_text=reply_text,
    )
    update = NS(effective_message=message, effective_chat=NS(id=G3, type="supergroup"))
    asyncio.run(bot.stats_cmd(update, NS(args=list(args))))
    return out[0]


assert stats_for().startswith("🥚 Диана")
assert stats_for(["Олег"]).startswith("🥚 Олег Ли") and stats_for(["@Alega_l"]).startswith("🥚 Олег Ли")
assert "Нашёл нескольких: Олег Ли, Олеся" in stats_for(["оле"]) and "Не нашёл «Вася»" in stats_for(["Вася"])
assert stats_for(reply_to=NS(sender_chat=None, from_user=NS(id=3, is_bot=False))).startswith("🥚 Олеся")
assert "Пока ни одного" in stats_for(reply_to=NS(sender_chat=NS(id=G3), from_user=NS(id=1087968824, is_bot=True)))
assert stats_for(entities=[NS(type="text_mention", user=NS(id=1))]).startswith("🥚 Олег Ли")

# the old chats table gains the new columns
old = bot.sqlite3.connect(os.path.join(tempfile.mkdtemp(), "old.db"))
old.execute(
    "CREATE TABLE members (chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, name TEXT, messages INTEGER NOT NULL DEFAULT 0, swears INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id))"
)
old.execute("CREATE TABLE chats (chat_id INTEGER PRIMARY KEY, title TEXT, hokage_id INTEGER, report_week TEXT)")
old.execute(
    "CREATE TABLE daily (chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL, swears INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id, day))"
)
old.commit()
bot.DB_PATH, saved = old.execute("PRAGMA database_list").fetchone()[2], bot.DB_PATH
bot.connect().close()
assert {r[1] for r in old.execute("PRAGMA table_info(chats)")} >= {"pace", "swear_level"}
assert "messages" in {r[1] for r in old.execute("PRAGMA table_info(daily)")}
assert "username" in {r[1] for r in old.execute("PRAGMA table_info(members)")}
bot.DB_PATH = saved

# --- handlers: every registered handler runs end to end on fakes ---------------
from telegram.constants import ChatMemberStatus  # noqa: E402

HG = -100999  # a fresh group for handler checks
sent = []
answers = []
edits = []


class FakeBot:
    username = "shinobi_test_bot"
    can_read_all_group_messages = False

    async def get_me(self):
        return self

    async def send_message(self, chat_id, text, **kw):
        sent.append((chat_id, text))

    async def get_chat_member(self, chat_id, user_id):
        return NS(status=ChatMemberStatus.ADMINISTRATOR if user_id == 1 else ChatMemberStatus.MEMBER)


def ctx(args=()):
    return NS(args=list(args), bot=FakeBot())


def msg(chat_type="supergroup", text="привет", user_id=1, name="Админ", **extra):
    replies = []

    async def reply_text(text, **kw):
        replies.append(text)

    message = NS(
        text=text,
        caption=None,
        sender_chat=None,
        from_user=NS(id=user_id, full_name=name, is_bot=False, username=None),
        reply_to_message=None,
        entities=[],
        reply_text=reply_text,
        **extra,
    )
    return NS(effective_message=message, effective_chat=NS(id=HG, type=chat_type, title="Тест")), replies


# private chat: every command answers with the help, nothing is counted
for cmd in (bot.help_cmd, bot.stats_cmd, bot.top_cmd, bot.mat_cmd, bot.chat_cmd, bot.settings_cmd):
    update, replies = msg("private")
    asyncio.run(cmd(update, ctx()))
    assert len(replies) == 1 and "группу" in replies[0].lower(), (cmd.__name__, replies)

# group: /start welcomes, "/start add" stays silent
update, replies = msg()
asyncio.run(bot.help_cmd(update, ctx()))
assert replies == [bot.WELCOME]
update, replies = msg()
asyncio.run(bot.help_cmd(update, ctx(["add"])))
assert replies == []

# messages are counted (also swears and anonymous admins), bots and anonymous senders are skipped
for _ in range(3):
    update, _r = msg(text="просто текст")
    asyncio.run(bot.on_message(update, ctx()))
update, _r = msg(text="блядь", user_id=2, name="Диана")
asyncio.run(bot.on_message(update, ctx()))
update, _r = msg(text="от бота", user_id=5, name="Бот")
update.effective_message.from_user.is_bot = True
asyncio.run(bot.on_message(update, ctx()))
with bot.db() as c2:
    rows = dict(c2.execute("SELECT user_id, messages FROM members WHERE chat_id = ?", (HG,)).fetchall())
assert rows == {1: 3, 2: 1}, rows

for cmd in (bot.stats_cmd, bot.top_cmd, bot.mat_cmd, bot.chat_cmd):
    update, replies = msg()
    asyncio.run(cmd(update, ctx()))
    assert len(replies) == 1 and replies[0], cmd.__name__
update, replies = msg()
asyncio.run(bot.mat_cmd(update, ctx()))
assert "Диана" in replies[0]

# settings: shown to everyone, changed only by admins
update, replies = msg()
asyncio.run(bot.settings_cmd(update, ctx()))
assert "Настройки" in replies[0]


def tap_setting(user_id, data):
    answers.clear()
    edits.clear()

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def edit_message_text(text, **kw):
        edits.append(text)

    query = NS(
        data=data,
        from_user=NS(id=user_id),
        message=NS(chat=NS(id=HG)),
        answer=answer,
        edit_message_text=edit_message_text,
    )
    asyncio.run(bot.settings_button(NS(callback_query=query), ctx()))


tap_setting(2, "s:pace:fast")  # not an admin
assert answers == [bot.NOT_ADMIN] and not edits
with bot.db() as c2:
    before = bot.chat_settings(c2, HG)
tap_setting(1, "s:pace:fast")
assert answers == ["Сохранил ✅"] and len(edits) == 1
with bot.db() as c2:
    assert bot.chat_settings(c2, HG)[0] == "fast" != before[0]
tap_setting(1, "s:pace:nonsense")  # unknown value changes nothing
assert answers == [None] and not edits
tap_setting(1, "garbage")
assert answers == [None]


# the bot joins, gets promoted, leaves
def member_update(old, new, chat_type="supergroup"):
    return NS(
        my_chat_member=NS(
            chat=NS(id=HG, type=chat_type, title="Тест"),
            old_chat_member=NS(status=old),
            new_chat_member=NS(status=new),
        )
    )


sent.clear()
asyncio.run(bot.membership(member_update(ChatMemberStatus.LEFT, ChatMemberStatus.MEMBER), ctx()))
assert len(sent) == 1 and sent[0][1].startswith(bot.WELCOME) and bot.CANT_READ in sent[0][1]
sent.clear()
asyncio.run(bot.membership(member_update(ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR), ctx()))
assert len(sent) == 1 and "начинаю считать" in sent[0][1]
sent.clear()
asyncio.run(bot.membership(member_update(ChatMemberStatus.MEMBER, ChatMemberStatus.LEFT), ctx()))
asyncio.run(bot.membership(member_update(ChatMemberStatus.LEFT, ChatMemberStatus.MEMBER, "private"), ctx()))
assert sent == []

# group is upgraded to a supergroup: stats move to the new id
NEW_HG = -1001000000999
update = NS(effective_message=NS(migrate_to_chat_id=NEW_HG, migrate_from_chat_id=None, chat_id=HG))
asyncio.run(bot.migrate_chat(update, ctx()))
with bot.db() as c2:
    assert c2.execute("SELECT COUNT(*) FROM members WHERE chat_id = ?", (HG,)).fetchone() == (0,)
    assert c2.execute("SELECT COUNT(*) FROM members WHERE chat_id = ?", (NEW_HG,)).fetchone() == (2,)

# the Sunday tick posts the weekly report once
sent.clear()
sunday = dt.datetime.now(TZ)
sunday += dt.timedelta(days=(bot.REPORT_WEEKDAY - sunday.weekday()) % 7)
sunday = sunday.replace(hour=21, minute=0)
with bot.db() as c2:
    c2.execute("DELETE FROM weekly")
    bot.record_message(c2, HG, 1, "Админ", 0, sunday, [], None)
real_now = bot.dt.datetime


class FrozenNow(real_now):
    @classmethod
    def now(cls, tz=None):
        return sunday


bot.dt = NS(**{k: getattr(dt, k) for k in dir(dt) if not k.startswith("__")})
bot.dt.datetime = FrozenNow
try:
    asyncio.run(bot.tick(ctx()))
    asyncio.run(bot.tick(ctx()))
finally:
    bot.dt = dt
assert len(sent) == 1 and "Итоги недели" in sent[0][1], sent

# --- limits: made-up swear words don't grow the database forever ---------------
G4 = -100444
with bot.db() as c2:
    long_word = "пизд" + "а" * 40
    bot.record_message(c2, G4, 1, "Олег", 2, now, ["бля", long_word])
    assert c2.execute("SELECT word FROM swear_words WHERE chat_id = ?", (G4,)).fetchall() == [("бля",)]
    assert c2.execute("SELECT swears FROM members WHERE chat_id = ?", (G4,)).fetchone() == (2,)  # still counted
    many = [f"пизд{'а' * i}" for i in range(1, 16)]
    bot.record_message(c2, G4, 2, "Дима", len(many), now, many + many[:3])
    rows = dict(c2.execute("SELECT word, count FROM swear_words WHERE chat_id = ? AND user_id = 2", (G4,)).fetchall())
    assert len(rows) == bot.MAX_WORDS_PER_MESSAGE and rows[many[0]] == 2, rows
    saved_cap, bot.MAX_WORDS_PER_MEMBER = bot.MAX_WORDS_PER_MEMBER, 11
    bot.record_message(c2, G4, 2, "Дима", 3, now, ["бля", "сука", many[0]])  # one new word fits, known ones count
    bot.MAX_WORDS_PER_MEMBER = saved_cap
    rows = dict(c2.execute("SELECT word, count FROM swear_words WHERE chat_id = ? AND user_id = 2", (G4,)).fetchall())
    assert len(rows) == 11 and rows["бля"] == 1 and "сука" not in rows and rows[many[0]] == 3, rows

# /stats with a huge name is cut, so the "not found" reply stays short
assert len(stats_for(["я" * 5000])) < 200

# --- commands per member are rate limited ---------------------------------------
assert all(bot.command_allowed(1, 7, now=100.0 + i) for i in range(bot.COMMAND_LIMIT))
assert not bot.command_allowed(1, 7, now=105.0)
assert bot.command_allowed(1, 8, now=105.0) and bot.command_allowed(2, 7, now=105.0)  # others, other chats
assert bot.command_allowed(1, 7, now=100.0 + bot.COMMAND_WINDOW + 1)  # the window moved on
calls = []


async def counted(update, context):
    calls.append(1)


limited = bot.throttled(counted)
for _ in range(bot.COMMAND_LIMIT + 3):
    update, _r = msg(user_id=42)
    asyncio.run(limited(update, ctx()))
assert len(calls) == bot.COMMAND_LIMIT

# --- /forget deletes one member's stats in one chat, only after their own tap -------
G5 = -100555
with bot.db() as c2:
    for _ in range(3):
        bot.record_message(c2, G5, 1, "Олег", 1, now, ["бля"])
        bot.record_message(c2, G5, 2, "Дима", 1, now, ["сука"])
        bot.record_message(c2, G3, 1, "Олег Ли", 0, now)
    bot.remember_chat(c2, G5, "G5")
    c2.execute("UPDATE chats SET hokage_id = 1 WHERE chat_id = ?", (G5,))
update, replies = msg()
update.effective_chat.id = G5
asyncio.run(bot.forget_cmd(update, ctx()))
assert replies == [bot.FORGET_ASK]
update, replies = msg()
update.effective_message.sender_chat = NS(id=G5)
asyncio.run(bot.forget_cmd(update, ctx()))
assert replies == [bot.FORGET_ANONYMOUS]


def tap_forget(user_id, data):
    answers.clear()
    edits.clear()

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def edit_message_text(text, **kw):
        edits.append(text)

    query = NS(
        data=data,
        from_user=NS(id=user_id),
        message=NS(chat=NS(id=G5)),
        answer=answer,
        edit_message_text=edit_message_text,
    )
    asyncio.run(bot.forget_button(NS(callback_query=query), ctx()))


def stats_rows(chat_id, user_id):
    with bot.db() as c2:
        return sum(
            c2.execute(f"SELECT COUNT(*) FROM {t} WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)).fetchone()[0]
            for t in bot.STATS_TABLES
        )


tap_forget(2, "f:1")  # someone else's button
assert answers == [bot.FORGET_NOT_YOURS] and stats_rows(G5, 1) > 0
tap_forget(1, "f:1")
assert answers == ["Удалил ✅"] and edits == [bot.FORGET_DONE]
assert stats_rows(G5, 1) == 0 and stats_rows(G5, 2) > 0 and stats_rows(G3, 1) > 0  # others and other chats stay
with bot.db() as c2:
    assert c2.execute("SELECT hokage_id FROM chats WHERE chat_id = ?", (G5,)).fetchone() == (None,)

# --- a group the bot left is deleted after RETENTION_DAYS, unless the bot is back ----
with bot.db() as c2:
    bot.remember_chat(c2, HG, "Тест")
asyncio.run(bot.membership(member_update(ChatMemberStatus.MEMBER, ChatMemberStatus.LEFT), ctx()))
with bot.db() as c2:
    left_at = c2.execute("SELECT left_at FROM chats WHERE chat_id = ?", (HG,)).fetchone()[0]
    assert left_at == dt.datetime.now(TZ).date().isoformat(), left_at
    bot.mark_left(c2, G5, now.date())
    assert bot.purge_left_chats(c2, now.date() + dt.timedelta(days=bot.RETENTION_DAYS)) == []
    bot.remember_chat(c2, G5, "back")  # added back: nothing is deleted
    assert G5 not in bot.purge_left_chats(c2, now.date() + dt.timedelta(days=99))
    bot.mark_left(c2, G5, now.date())
    assert bot.purge_left_chats(c2, now.date() + dt.timedelta(days=bot.RETENTION_DAYS + 1)) == [G5]
    assert c2.execute("SELECT COUNT(*) FROM chats WHERE chat_id = ?", (G5,)).fetchone() == (0,)
assert stats_rows(G5, 2) == 0 and stats_rows(G3, 1) > 0

# --- group -> supergroup adds up rows that already exist under the new id, swear words too ----
OLD, NEW = -400, -1000000000400
with bot.db() as c2:
    bot.record_message(c2, OLD, 1, "Олег", 2, now, ["бля", "бля"])
    bot.set_setting(c2, OLD, "pace", "slow")
    bot.record_message(c2, NEW, 1, "Олег", 1, now, ["бля"])  # the supergroup already saw a message
update = NS(effective_message=NS(migrate_to_chat_id=None, migrate_from_chat_id=OLD, chat_id=NEW))
asyncio.run(bot.migrate_chat(update, ctx()))
with bot.db() as c2:
    for t in (*bot.STATS_TABLES, "chats"):
        assert c2.execute(f"SELECT COUNT(*) FROM {t} WHERE chat_id = ?", (OLD,)).fetchone() == (0,), t
    assert c2.execute("SELECT messages, swears FROM members WHERE chat_id = ?", (NEW,)).fetchone() == (2, 3)
    assert c2.execute("SELECT messages, swears FROM daily WHERE chat_id = ?", (NEW,)).fetchone() == (2, 3)
    assert bot.top_swears(c2, NEW) == [("бля", 3)]
    assert bot.chat_settings(c2, NEW)[0] == "slow"

# --- the optional allowlist: the bot leaves other groups and counts nothing there -------
left = []


class LeavingBot(FakeBot):
    async def leave_chat(self, chat_id):
        left.append(chat_id)


bot.ALLOWED_CHATS = frozenset({G3})
try:
    update, _r = msg(text="блядь")
    asyncio.run(bot.on_message(update, NS(args=[], bot=LeavingBot())))
    asyncio.run(bot.membership(member_update(ChatMemberStatus.LEFT, ChatMemberStatus.MEMBER), NS(bot=LeavingBot())))
finally:
    bot.ALLOWED_CHATS = frozenset()
assert left == [HG, HG]
with bot.db() as c2:
    assert c2.execute("SELECT COUNT(*) FROM members WHERE chat_id = ?", (HG,)).fetchone() == (0,)

# --- errors are logged by ids, without the update's text ------------------------------
import logging  # noqa: E402

records = []
handler = logging.Handler()
handler.emit = records.append
bot.log.addHandler(handler)
update, _r = msg(text="секретный текст")
update.update_id = 77
asyncio.run(bot.on_error(update, NS(error=ValueError("boom"))))
bot.log.removeHandler(handler)
assert len(records) == 1 and records[0].getMessage() == f"Error handling update 77 in chat {HG}"
assert records[0].exc_info[1].args == ("boom",)

# --- sentry is off unless SENTRY_DSN is set; the bot token and message texts never reach it -----
import httpx  # noqa: E402
import sentry_sdk  # noqa: E402
from sentry_sdk.transport import Transport  # noqa: E402

os.environ.pop("SENTRY_DSN", None)
assert bot.init_sentry() is False

TOKEN = "123456789:AAFake-Token_value"
os.environ["TELEGRAM_BOT_TOKEN"] = TOKEN
envelopes = []


class Capture(Transport):
    def capture_envelope(self, envelope):
        envelopes.append(envelope.serialize().decode())


os.environ["SENTRY_DSN"] = "https://key@o0.ingest.sentry.io/1"
assert bot.init_sentry(transport=Capture()) is True
os.environ.pop("SENTRY_DSN")

# what PTB does: Bot API calls over httpx with the token in the URL, then a handler fails with a text in a local
with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))) as client:
    client.post(f"https://api.telegram.org/bot{TOKEN}/getUpdates")
sentry_sdk.add_breadcrumb(category="custom", message=f"GET https://api.telegram.org/bot{TOKEN}/getMe")
sentry_sdk.add_breadcrumb(category="custom", message="GET https://api.telegram.org/bot987654:Other-Token/getMe")


def failing_handler():
    text = "-".join(["secret", "message", "text"])  # noqa: F841 (a local variable Sentry must not send)
    raise RuntimeError(f"failed at https://api.telegram.org/bot{TOKEN}/sendMessage")


try:
    failing_handler()
except RuntimeError as exc:
    asyncio.run(bot.on_error(NS(update_id=5, effective_chat=NS(id=HG)), NS(error=exc)))
sentry_sdk.flush()
sentry_sdk.get_client().close()
sent_to_sentry = "".join(envelopes)
assert "RuntimeError" in sent_to_sentry and "failing_handler" in sent_to_sentry  # the event did go out
assert TOKEN not in sent_to_sentry and "AAFake" not in sent_to_sentry and "Other-Token" not in sent_to_sentry
assert "bot[token]" in sent_to_sentry  # the custom breadcrumbs are kept, scrubbed
assert "secret-message-text" not in sent_to_sentry and "api.telegram.org/bot123" not in sent_to_sentry
os.environ.pop("TELEGRAM_BOT_TOKEN")

print("ok")


def test_all_checks_ran():
    # The checks above run at import time (a failed assert is a collection error); pytest needs one test to report.
    assert True
