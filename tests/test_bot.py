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
    "хуй", "нахуй", "похуй", "хуёво", "хуя", "охуеть", "пизда", "спиздил", "пиздец", "ебать", "заебал", "наебал",
    "выебываться", "отъебись", "уебок", "ебёт", "долбоёб", "бля", "блять", "блядь", "сука", "суки", "сукин",
    "мудак", "мудила", "пидор", "гандон", "залупа", "шлюха", "fuck", "blyat", "pizdec",
]
for word in swears:
    assert bot.count_swears(word) == 1, word
innocent = [
    "употреблять", "оскорблять", "страхуй", "себе", "небо", "хлеб", "учеба", "сукно", "мудрый", "пиджак", "худой",
    "хулиган", "хуже", "гребень", "колебаться", "ребенок", "оскорбление", "истребитель", "Себастьян", "потребовать",
    "застрахуй", "психует", "скребет", "погребать", "ребята", "дебаты", "амеба", "лебедь", "щебень", "бляшка",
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
assert "Олег — Генин" in stats and "Сообщений: 100\nсегодня 100 · за неделю 100" in stats and "До ранга ⚔️ Чунин: ещё 200" in stats
assert "Место по сообщениям: 2 из 2" in stats and "Матов: 0" in stats and "святой" in stats and "Место по матам" not in stats
stats = bot.stats_text(conn, CHAT, 2, now.date())
assert "👒 Дима — Хокаге" in stats and "Место по сообщениям: 1 из 2" in stats
assert "Матов: 21\nсегодня 12 · за неделю 21" in stats and "Место по матам: 1 из 2" in stats
assert "Мат примерно в каждом 5-м сообщении" in stats, stats
assert "Пока ни одного" in bot.stats_text(conn, CHAT, 999, now.date())
top = bot.top_text(conn, CHAT)
assert top.index("Дима") < top.index("Олег") and "1. 👒 Дима — 💬 101 · 🤬 21" in top and "2. 🥷 Олег — 💬 100 · 🤬 0" in top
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

    message = NS(sender_chat=None, from_user=NS(id=2, full_name="Диана", is_bot=False), reply_to_message=reply_to, entities=list(entities), reply_text=reply_text)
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
old.execute("CREATE TABLE members (chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, name TEXT, messages INTEGER NOT NULL DEFAULT 0, swears INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id))")
old.execute("CREATE TABLE chats (chat_id INTEGER PRIMARY KEY, title TEXT, hokage_id INTEGER, report_week TEXT)")
old.execute("CREATE TABLE daily (chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL, swears INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id, day))")
old.commit()
bot.DB_PATH, saved = old.execute("PRAGMA database_list").fetchone()[2], bot.DB_PATH
bot.connect().close()
assert {r[1] for r in old.execute("PRAGMA table_info(chats)")} >= {"pace", "swear_level"}
assert "messages" in {r[1] for r in old.execute("PRAGMA table_info(daily)")}
assert "username" in {r[1] for r in old.execute("PRAGMA table_info(members)")}
bot.DB_PATH = saved

print("ok")
