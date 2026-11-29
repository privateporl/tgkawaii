"""Кавайный бот для Telegram Business.

Бот подключается к твоему аккаунту через Настройки -> Telegram для бизнеса -> Чат-боты.
Вход в сессию аккаунта не нужен: нужен только токен бота от @BotFather.

Как работает: ты пишешь сообщение в личном чате -> бот присылает это сообщение
как business_message -> отправляет кавайную версию от твоего имени и удаляет оригинал.
"""
import asyncio
import json
from datetime import datetime, timezone
import logging
import os
import re
import ssl
import sys
import urllib.request
from collections import defaultdict, deque
from pathlib import Path

import certifi
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BusinessConnection, Message, ReplyParameters
from dotenv import load_dotenv

from kawaii import kawaiify

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    sys.exit("Заполни BOT_TOKEN в файле .env (см. README.md)")
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)  # необязательно

STATE_FILE = Path(__file__).with_name("state.json")

# Трогаем только сообщения, написанные ПОСЛЕ запуска бота.
START_TIME = datetime.now(timezone.utc)
# Сообщения старше этого возраста (в секундах) тоже пропускаем: например, если пропадала сеть
# и Telegram доставил накопившееся разом. 0 = не ограничивать.
MAX_MESSAGE_AGE = int(os.getenv("MAX_MESSAGE_AGE", "120") or 0)

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("kawaii")

# Эти «автоматические» сущности можно пересылать как простой текст.
# Любое другое форматирование (жирный, код, скрытые ссылки, премиум-эмодзи) не трогаем.
SAFE_ENTITIES = {"url", "mention", "hashtag", "cashtag", "bot_command", "email", "phone_number"}

HELP = (
    "Кавайный бот (≧◡≦)\n\n"
    "Подключение: Настройки Telegram -> Telegram для бизнеса -> Чат-боты -> выбери этого бота "
    "и включи права «отвечать на сообщения» и «удалять сообщения».\n\n"
    "Команды здесь, в чате с ботом:\n"
    "/on - включить везде\n/off - выключить везде\n/status - статус\n\n"
    "Команды в любом личном чате (бот удалит их сам, ответ придет сюда):\n"
    ".kawaii chat off - выключить в этом чате\n.kawaii chat on - включить обратно\n"
    "\\текст - отправить без кавая"
)


# ---------- Состояние ----------
def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    return {
        "enabled": bool(data.get("enabled", True)),
        "disabled_chats": list(data.get("disabled_chats", [])),
        "connections": dict(data.get("connections", {})),  # business_connection_id -> user_id владельца
    }


def save_state() -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


state = load_state()
locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)  # порядок сообщений внутри чата
sent_by_bot: deque = deque(maxlen=1000)  # (chat_id, message_id) наших отправок: защита от зацикливания

dp = Dispatcher()


# ---------- Вспомогательное ----------
def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID or user_id in state["connections"].values()


async def owner_of(bot: Bot, connection_id: str) -> int | None:
    uid = state["connections"].get(connection_id)
    if uid:
        return uid
    try:
        conn = await bot.get_business_connection(connection_id)
    except TelegramAPIError:
        return None
    if not conn.is_enabled:
        return None
    state["connections"][connection_id] = conn.user.id
    save_state()
    return conn.user.id


async def notify(bot: Bot, user_id: int, text: str) -> None:
    """Сообщение владельцу в личку с ботом (собеседник его не видит)."""
    try:
        await bot.send_message(user_id, text)
    except TelegramAPIError as e:
        log.info("Не удалось написать владельцу (нужно нажать /start у бота): %s", e)


async def send_text(bot: Bot, **kwargs):
    try:
        return await bot.send_message(**kwargs)
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after + 1)
        return await bot.send_message(**kwargs)


async def delete_business(bot: Bot, connection_id: str, message_ids: list[int]) -> bool:
    try:
        await bot.delete_business_messages(business_connection_id=connection_id, message_ids=message_ids)
        return True
    except TelegramAPIError as e:
        log.warning("Не удалось удалить сообщение: %s", e)
        return False


async def replace_message(bot: Bot, message: Message, new_text: str) -> None:
    """Сначала отправляем новую версию, и только потом удаляем оригинал: ничего не потеряется."""
    bcid = message.business_connection_id
    chat_id = message.chat.id
    async with locks[chat_id]:
        kwargs = {"chat_id": chat_id, "text": new_text, "business_connection_id": bcid}
        if message.reply_to_message:
            kwargs["reply_parameters"] = ReplyParameters(message_id=message.reply_to_message.message_id)
        try:
            try:
                sent = await send_text(bot, **kwargs)
            except TelegramBadRequest:
                if "reply_parameters" not in kwargs:
                    raise
                kwargs.pop("reply_parameters")
                sent = await send_text(bot, **kwargs)
        except TelegramAPIError as e:
            # Например, собеседник не писал последние 24 часа: оставляем оригинал как есть
            log.warning("Не удалось отправить кавайную версию: %s", e)
            return

        sent_by_bot.append((chat_id, sent.message_id))
        if not await delete_business(bot, bcid, [message.message_id]):
            # Оригинал удалить не вышло: убираем и новую версию, чтобы не было дубля
            await delete_business(bot, bcid, [sent.message_id])


async def handle_chat_command(bot: Bot, message: Message, owner: int) -> None:
    args = message.text.split()[1:]
    chat_id = message.chat.id
    if args == ["chat", "off"]:
        if chat_id not in state["disabled_chats"]:
            state["disabled_chats"].append(chat_id)
        save_state()
        reply = f"Кавай выключен в чате {chat_id}"
    elif args == ["chat", "on"]:
        if chat_id in state["disabled_chats"]:
            state["disabled_chats"].remove(chat_id)
        save_state()
        reply = f"Кавай включен в чате {chat_id}"
    else:
        here = "выкл" if chat_id in state["disabled_chats"] else "вкл"
        glob = "вкл" if state["enabled"] else "выкл"
        reply = f"Кавай глобально: {glob}, в чате {chat_id}: {here}\n.kawaii chat on|off"
    await notify(bot, owner, reply)
    await delete_business(bot, message.business_connection_id, [message.message_id])


# ---------- Подключение / отключение бота в Telegram Business ----------
@dp.business_connection()
async def on_connection(conn: BusinessConnection, bot: Bot) -> None:
    if not conn.is_enabled:
        state["connections"].pop(conn.id, None)
        save_state()
        log.info("Бот отключен от аккаунта %s", conn.user.id)
        return

    state["connections"][conn.id] = conn.user.id
    save_state()

    rights = getattr(conn, "rights", None)
    can_reply = getattr(rights, "can_reply", getattr(conn, "can_reply", None))
    can_delete = getattr(rights, "can_delete_all_messages", None)
    log.info("Подключен аккаунт %s (reply=%s, delete_all=%s)", conn.user.id, can_reply, can_delete)

    text = "Подключено! Кавай включен (≧◡≦)"
    if can_reply is False or can_delete is False:
        text += (
            "\n\nВнимание: боту выданы не все права. Нужны «отвечать на сообщения» и "
            "«удалять сообщения» (Настройки -> Telegram для бизнеса -> Чат-боты)."
        )
    await notify(bot, conn.user.id, text)


# ---------- Главный обработчик ----------
@dp.business_message()
async def on_business_message(message: Message, bot: Bot) -> None:
    bcid = message.business_connection_id
    if not bcid or not message.from_user:
        return
    # Сообщения, которые отправил сам бот от твоего имени, пропускаем (иначе будет цикл)
    if getattr(message, "sender_business_bot", None) is not None:
        return
    if (message.chat.id, message.message_id) in sent_by_bot:
        return

    # Старые сообщения (написанные до запуска бота или давно) не трогаем
    msg_date = message.date if message.date.tzinfo else message.date.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - msg_date).total_seconds()
    if msg_date < START_TIME or (MAX_MESSAGE_AGE and age > MAX_MESSAGE_AGE):
        log.info("Пропускаю старое сообщение (возраст %d с, написано до запуска: %s)",
                 age, msg_date < START_TIME)
        return

    owner = await owner_of(bot, bcid)
    if owner is None or message.from_user.id != owner:
        return  # пишет собеседник, а не ты

    text = message.text
    if not text:
        return  # медиа, стикеры и т.п. не трогаем

    if text.startswith(".kawaii"):
        await handle_chat_command(bot, message, owner)
        return

    if not state["enabled"] or message.chat.id in state["disabled_chats"]:
        return

    # Обратный слэш в начале = отправить как есть: \привет -> привет
    if text.startswith("\\"):
        if len(text) > 1:
            await replace_message(bot, message, text[1:])
        return

    # Команды ботов и команды вида .something не трогаем
    if text.startswith("/") or (text.startswith(".") and len(text) > 1 and text[1].isalnum()):
        return

    if message.entities and any(e.type not in SAFE_ENTITIES for e in message.entities):
        return

    new_text = kawaiify(text)
    if new_text == text or len(new_text) > 4096:
        return

    await replace_message(bot, message, new_text)


# ---------- Команды в личке с ботом ----------
@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(HELP)


@dp.message(Command("on", "off", "status"))
async def cmd_toggle(message: Message, command: CommandObject) -> None:
    if not message.from_user or not is_owner(message.from_user.id):
        await message.answer("Этот бот личный. Сначала подключи его в Telegram для бизнеса (см. /start).")
        return
    if command.command == "on":
        state["enabled"] = True
        save_state()
        await message.answer("Кавай включен (≧◡≦)")
    elif command.command == "off":
        state["enabled"] = False
        save_state()
        await message.answer("Кавай выключен")
    else:
        glob = "вкл" if state["enabled"] else "выкл"
        await message.answer(f"Кавай глобально: {glob}\nОтключено чатов: {len(state['disabled_chats'])}")


def detect_proxy() -> str | None:
    """Прокси: PROXY_URL из .env, иначе системный (переменные окружения, а на Windows
    еще и настройки прокси из системы), иначе без прокси."""
    explicit = os.getenv("PROXY_URL", "").strip()
    if explicit:
        return None if explicit.lower() in ("none", "off", "no") else explicit
    proxies = urllib.request.getproxies()
    url = proxies.get("https") or proxies.get("http") or proxies.get("socks")
    if url and url.startswith("socks://"):
        url = "socks5://" + url[len("socks://"):]
    return url or None


def use_system_certs(session: AiohttpSession) -> None:
    """Проверка сертификатов через системное хранилище Windows, а не только через certifi.
    Так работают антивирусы и прокси, которые подменяют сертификат своим корневым.
    Можно указать свой корневой сертификат в .env: CA_FILE=C:\\path\\cert.pem"""
    ca_file = os.getenv("CA_FILE", "").strip()
    ctx = None
    if ca_file:
        ctx = ssl.create_default_context(cafile=certifi.where())
        ctx.load_verify_locations(cafile=ca_file)
        log.info("Дополнительный сертификат: %s", ca_file)
    else:
        try:
            import truststore

            ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            log.info("Сертификаты проверяются через системное хранилище")
        except ImportError:
            log.warning("Пакет truststore не установлен: выполни pip install -r requirements.txt")
    init = getattr(session, "_connector_init", None)
    if ctx is not None and isinstance(init, dict):
        init["ssl"] = ctx


async def main() -> None:
    proxy = detect_proxy()
    if proxy:
        log.info("Использую прокси: %s", re.sub(r"//[^@/]*@", "//***@", proxy))
        session = AiohttpSession(proxy=proxy)
    else:
        log.info("Прокси не найден, подключаюсь напрямую")
        session = AiohttpSession()
    use_system_certs(session)
    bot = Bot(BOT_TOKEN, session=session)  # без parse_mode: текст отправляется как есть
    me = await bot.get_me()
    log.info("Бот @%s запущен. Ctrl+C чтобы остановить.", me.username)
    await dp.start_polling(
        bot,
        allowed_updates=["message", "business_connection", "business_message"],
        drop_pending_updates=True,  # то, что накопилось, пока бот был выключен, не обрабатываем
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
