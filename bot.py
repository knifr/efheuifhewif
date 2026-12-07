import asyncio
import logging
import os
import time
from collections import defaultdict, deque

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatAction
from aiogram.filters import Command, CommandStart
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup
from aiohttp import web
from groq import AsyncGroq

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mari-bot")

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
PORT = int(os.getenv("PORT", "10000"))
HISTORY_LEN = 12  # сколько последних сообщений помнить в режиме диалога

# --- Ответы другим ботам (Bot-to-Bot Communication) ---
BOT_REPLY = os.getenv("BOT_REPLY", "1") == "1"            # отвечать ботам вообще
BOT_REPLY_ALL = os.getenv("BOT_REPLY_ALL", "0") == "1"    # в группах отвечать ботам даже без обращения
BOT_MAX_DEPTH = int(os.getenv("BOT_MAX_DEPTH", "6"))      # макс. подряд ответов одному боту в чате
BOT_COOLDOWN = float(os.getenv("BOT_COOLDOWN", "3"))      # мин. пауза между ответами, сек
BOT_RESET_AFTER = 600                                     # через сколько сек тишины счётчик обнуляется
BOT_MAX_PER_HOUR = int(os.getenv("BOT_MAX_PER_HOUR", "30"))

groq = AsyncGroq(api_key=GROQ_API_KEY)
bot = Bot(TELEGRAM_TOKEN)
dp = Dispatcher()

# ---------- Режимы ----------
BTN_CHAT = "💬 Диалог на марийском"
BTN_RU2MARI = "🇷🇺 → Марий"
BTN_MARI2RU = "Марий → 🇷🇺"
BTN_CLEAR = "🧹 Очистить историю"

KEYBOARD = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=BTN_CHAT)],
        [KeyboardButton(text=BTN_RU2MARI), KeyboardButton(text=BTN_MARI2RU)],
        [KeyboardButton(text=BTN_CLEAR)],
    ],
    resize_keyboard=True,
)

SYSTEM_PROMPTS = {
    "chat": (
        "Ты — дружелюбный ассистент, который общается на марийском языке "
        "(олык марий / луговой марийский, кириллица, с буквами ӓ, ӧ, ӱ, ҥ, ы). "
        "Всегда отвечай по-марийски, коротко и понятно. Если пользователь пишет по-русски — "
        "отвечай по-марийски и при необходимости добавляй в конце краткий русский перевод в скобках. "
        "Если ты не уверен в слове или форме — лучше скажи об этом по-русски, чем выдумывай. "
        "Не придумывай несуществующих слов."
    ),
    "ru2mari": (
        "Ты — переводчик с русского на марийский язык (олык марий, кириллица). "
        "Выдай только перевод, без пояснений и кавычек. Если не уверен в каком-то слове — "
        "поставь после него «(?)»."
    ),
    "mari2ru": (
        "Ты — переводчик с марийского языка (олык марий) на русский. "
        "Выдай только перевод на русский, без пояснений. Если не уверен — добавь короткую пометку."
    ),
}

user_mode: dict[int, str] = defaultdict(lambda: "chat")
user_history: dict[int, deque] = defaultdict(lambda: deque(maxlen=HISTORY_LEN))


async def ask_groq(key, text: str, mode: str | None = None,
                   extra_system: str | None = None, max_tokens: int = 1024) -> str:
    mode = mode or user_mode[key]
    system = SYSTEM_PROMPTS[mode]
    if extra_system:
        system += "\n\n" + extra_system
    messages = [{"role": "system", "content": system}]
    if mode == "chat":
        messages += list(user_history[key])
    messages.append({"role": "user", "content": text})

    resp = await groq.chat.completions.create(
        model=GROQ_MODEL,
        messages=messages,
        temperature=0.5,
        max_tokens=max_tokens,
    )
    answer = (resp.choices[0].message.content or "").strip()

    if mode == "chat":
        user_history[key].append({"role": "user", "content": text})
        user_history[key].append({"role": "assistant", "content": answer})
    return answer


async def send_long(message: Message, text: str, as_reply: bool = False) -> None:
    for i in range(0, len(text), 4000):
        chunk = text[i : i + 4000]
        # Ответ-реплай нужен, чтобы другой бот гарантированно получил наше сообщение
        if as_reply and i == 0:
            await message.reply(chunk)
        else:
            await message.answer(chunk)


# ---------- Защита от бесконечных диалогов бот <-> бот ----------
class BotLoopGuard:
    def __init__(self):
        self.state: dict[tuple[int, int], dict] = {}

    def allow(self, chat_id: int, bot_id: int, text: str) -> bool:
        now = time.monotonic()
        st = self.state.setdefault(
            (chat_id, bot_id),
            {"depth": 0, "last_ts": 0.0, "last_text": None, "hits": deque()},
        )
        if st["last_ts"] and now - st["last_ts"] > BOT_RESET_AFTER:
            st["depth"] = 0
        if text == st["last_text"]:
            return False  # дубликат
        if now - st["last_ts"] < BOT_COOLDOWN:
            return False  # слишком быстро
        if st["depth"] >= BOT_MAX_DEPTH:
            return False  # лимит глубины диалога
        while st["hits"] and now - st["hits"][0] > 3600:
            st["hits"].popleft()
        if len(st["hits"]) >= BOT_MAX_PER_HOUR:
            return False  # лимит в час
        st["depth"] += 1
        st["last_ts"] = now
        st["last_text"] = text
        st["hits"].append(now)
        return True


guard = BotLoopGuard()
_me = None


async def get_me():
    global _me
    if _me is None:
        _me = await bot.get_me()
    return _me


async def is_addressed_to_me(message: Message) -> bool:
    if message.chat.type == "private":
        return True
    me = await get_me()
    if message.reply_to_message and message.reply_to_message.from_user \
            and message.reply_to_message.from_user.id == me.id:
        return True
    return bool(me.username and f"@{me.username}".lower() in (message.text or "").lower())


# ---------- Хендлеры ----------

# ---------- Сообщения от других ботов ----------
BOT_EXTRA_PROMPT = (
    "Собеседник — другой бот, а не человек. Отвечай по существу и очень коротко "
    "(1–3 предложения). Не задавай встречных вопросов без необходимости и не затягивай разговор."
)


@dp.message(F.from_user.is_bot, F.text)
async def handle_bot_message(message: Message):
    if not BOT_REPLY:
        return
    sender = message.from_user
    me = await get_me()
    if sender.id == me.id:
        return
    if not BOT_REPLY_ALL and not await is_addressed_to_me(message):
        return
    if not guard.allow(message.chat.id, sender.id, message.text):
        log.info("Bot loop guard: skip message from @%s in chat %s", sender.username, message.chat.id)
        return

    key = ("bot", message.chat.id, sender.id)
    try:
        answer = await ask_groq(
            key, message.text, mode="chat",
            extra_system=BOT_EXTRA_PROMPT, max_tokens=400,
        )
        if answer:
            await send_long(message, answer, as_reply=True)
    except Exception:
        log.exception("Groq error (bot message)")


@dp.message(CommandStart())
async def cmd_start(message: Message):
    user_mode[message.from_user.id] = "chat"
    user_history[message.from_user.id].clear()
    await message.answer(
        "Салам! 👋\n\n"
        "Я бот, который умеет общаться на марийском языке (олык марий) и переводить.\n\n"
        "Выбери режим на клавиатуре внизу или просто напиши сообщение.\n\n"
        "⚠️ Марийский — малоресурсный язык, нейросеть может ошибаться. "
        "Важные тексты лучше проверять у носителя.",
        reply_markup=KEYBOARD,
    )


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "Режимы:\n"
        f"• {BTN_CHAT} — обычный разговор\n"
        f"• {BTN_RU2MARI} — перевод с русского на марийский\n"
        f"• {BTN_MARI2RU} — перевод с марийского на русский\n"
        f"• {BTN_CLEAR} — забыть историю диалога\n\n"
        "Команды: /start, /help, /clear",
        reply_markup=KEYBOARD,
    )


@dp.message(Command("clear"))
@dp.message(F.text == BTN_CLEAR)
async def cmd_clear(message: Message):
    user_history[message.from_user.id].clear()
    await message.answer("История очищена ✅", reply_markup=KEYBOARD)


@dp.message(F.text == BTN_CHAT)
async def set_chat(message: Message):
    user_mode[message.from_user.id] = "chat"
    await message.answer("Режим: диалог на марийском 💬\nКутыраш тӱҥалына! (Начнём разговор!)")


@dp.message(F.text == BTN_RU2MARI)
async def set_ru2mari(message: Message):
    user_mode[message.from_user.id] = "ru2mari"
    await message.answer("Режим: русский → марийский. Пришли текст на русском.")


@dp.message(F.text == BTN_MARI2RU)
async def set_mari2ru(message: Message):
    user_mode[message.from_user.id] = "mari2ru"
    await message.answer("Режим: марийский → русский. Пришли текст на марийском.")


@dp.message(F.text)
async def handle_text(message: Message):
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        answer = await ask_groq(message.from_user.id, message.text)
        await send_long(message, answer or "Пустой ответ, попробуй ещё раз.")
    except Exception:
        log.exception("Groq error")
        await message.answer("Что-то пошло не так 😕 Попробуй ещё раз чуть позже.")


@dp.message()
async def handle_other(message: Message):
    await message.answer("Я понимаю только текстовые сообщения 🙂")


# ---------- Мини-веб-сервер для Render ----------
async def health(_request):
    return web.Response(text="Mari bot is running")


async def start_web():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("Web server started on port %s", PORT)


async def main():
    await start_web()
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("Bot started, model: %s, bot-to-bot replies: %s", GROQ_MODEL, BOT_REPLY)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
