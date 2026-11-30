"""AI tools (run the way the runner runs them), the integration object, the bot texts and the lifecycle."""

import json
import re

from aiogram import Bot
from aiogram.methods import SendMessage, SetMyCommands, SetWebhook

from app.ai import tools as ai_tools
from app.config import settings
from app.integrations import INTEGRATIONS
from app.integrations.telegram_bot import bot as tg_bot
from app.integrations.telegram_bot import client, i18n, integration
from app.integrations.telegram_bot.tools import NO_CHATS, NO_FOUND, TOOLS
from tests.integrations.telegram_bot.conftest import CUSTOMER_ID, business_message, connect, feed, hours_ago

TOOL = {t.name: t for t in TOOLS}


def test_integration_object():
    assert integration.id == "telegram_bot" and integration.title == "Telegram"
    assert INTEGRATIONS.index(integration) < [i.id for i in INTEGRATIONS].index("telegram")
    assert {t.name for t in TOOLS} == {"telegram_bot_list_chats", "telegram_bot_read_messages",
                                       "telegram_bot_search_messages", "telegram_bot_send_message"}
    assert [t.name for t in TOOLS if t.gated] == ["telegram_bot_send_message"]
    assert integration.demo_tool is None and integration.demo_approval is None
    assert TOOL["telegram_bot_send_message"].summarize({"chat": "Ali", "text": "Hi"}) == ("Reply in Telegram to Ali", "Hi")


async def test_tools_not_connected(user):
    out = await ai_tools.execute(user.id, "telegram_bot_list_chats", {})
    assert "not connected" in out


async def test_tools_empty_vs_content(user):
    await connect(user.id)
    assert await ai_tools.execute(user.id, "telegram_bot_list_chats", {}) == NO_CHATS
    await feed(business_message(message_id=1, text="Do you deliver to Samarkand?"))
    listed = json.loads(await ai_tools.execute(user.id, "telegram_bot_list_chats", {"limit": 5}))
    assert listed["items"][0]["title"] == "Ali"
    read = json.loads(await ai_tools.execute(user.id, "telegram_bot_read_messages", {"chat": "@ali_shop"}))
    assert read["chat"]["title"] == "Ali" and read["items"][0]["text"].startswith("Do you deliver")
    found = json.loads(await ai_tools.execute(user.id, "telegram_bot_search_messages", {"query": "samarkand"}))
    assert found["items"][0]["chat_title"] == "Ali"
    assert await ai_tools.execute(user.id, "telegram_bot_search_messages", {"query": "zzz"}) == NO_FOUND
    out = await ai_tools.execute(user.id, "telegram_bot_read_messages", {"chat": "Nobody"})
    assert out.startswith("Error") and "No chat matches" in out


async def test_send_tool(user, session):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi"))
    out = json.loads(await ai_tools.execute(user.id, "telegram_bot_send_message", {"chat": "ali", "text": "Salom!"}))
    assert out["sent"] is True and out["chat"] == "Ali"
    assert session.of(SendMessage)[-1].text == "Salom!"


async def test_send_tool_window_closed_is_explained(user):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi", date=hours_ago(48)))
    out = await ai_tools.execute(user.id, "telegram_bot_send_message", {"chat": str(CUSTOMER_ID), "text": "x"})
    assert out.startswith("Error") and "24 hours" in out


async def test_ambiguous_chat(user):
    await connect(user.id)
    await feed(business_message(chat_id=CUSTOMER_ID + 20, from_id=CUSTOMER_ID + 20, message_id=1, text="a",
                                customer_name="Aziz One", customer_username=None))
    await feed(business_message(chat_id=CUSTOMER_ID + 21, from_id=CUSTOMER_ID + 21, message_id=1, text="b",
                                customer_name="Aziz Two", customer_username=None))
    out = await ai_tools.execute(user.id, "telegram_bot_read_messages", {"chat": "aziz"})
    assert "Several chats match" in out
    ok = json.loads(await ai_tools.execute(user.id, "telegram_bot_read_messages", {"chat": "Aziz Two"}))
    assert ok["chat"]["title"] == "Aziz Two"


# --------------------------------------------------------------------------- i18n


def _placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", text))


def test_locales_have_identical_keys_and_placeholders():
    en = i18n.catalog("en")
    assert en
    for lang in i18n.LANGUAGES:
        cat = i18n.catalog(lang)
        assert set(cat) == set(en), (lang, set(cat) ^ set(en))
        for key, text in en.items():
            assert _placeholders(cat[key]) == _placeholders(text), (lang, key)
            assert cat[key].strip(), (lang, key)


def test_t_fallbacks():
    assert i18n.t("language.saved", "ru") == "Язык: русский."
    assert i18n.t("language.saved", "de") == "Language: English."
    assert i18n.t("no.such.key", "uz") == "no.such.key"
    assert "@x_bot" in i18n.t("start.how_to", "uz", bot_username="x_bot")
    assert i18n.normalize("uz-Latn") == "uz" and i18n.normalize("en-US") == "en" and i18n.normalize(None) == "en"
    assert i18n.normalize("kk") == "en"


def test_bot_commands_fit_telegram_limits():
    for lang in i18n.LANGUAGES:
        for c in tg_bot.COMMANDS:
            assert 1 <= len(i18n.t(f"commands.{c}", lang)) <= 256


# --------------------------------------------------------------------------- lifecycle


async def test_webhook_requires_https(session, monkeypatch):
    monkeypatch.setattr(settings, "BACKEND_PUBLIC_URL", "http://insecure.example")
    await tg_bot.start()
    assert client.configured() is False and not session.of(SetWebhook)
    await tg_bot.stop()

    monkeypatch.setattr(settings, "BACKEND_PUBLIC_URL", "https://api.example.uz")
    client.set_bot(Bot(settings.TELEGRAM_BOT_TOKEN, session=session))  # stop() closed the previous one
    await tg_bot.start()
    assert client.configured() is True
    for task in list(tg_bot._tasks):
        if task.get_name() == "telegram_bot-webhook":
            await task
    [call] = session.of(SetWebhook)
    assert call.url == "https://api.example.uz/api/v1/connectors/telegram_bot/webhook"
    assert call.secret_token == settings.TELEGRAM_BOT_WEBHOOK_SECRET
    assert call.allowed_updates == client.ALLOWED_UPDATES
    assert len(session.of(SetMyCommands)) == 4
    bot_before = client._bot
    await tg_bot.stop()
    assert tg_bot._tasks == [] and client._bot is None
    client.set_bot(bot_before)


async def test_public_url_overrides_backend_url(session, monkeypatch):
    monkeypatch.setattr(settings, "BACKEND_PUBLIC_URL", "http://192.168.1.5:8000")
    monkeypatch.setattr(settings, "TELEGRAM_BOT_PUBLIC_URL", "https://abc.trycloudflare.com/")
    assert tg_bot.webhook_url() == "https://abc.trycloudflare.com/api/v1/connectors/telegram_bot/webhook"
    assert tg_bot.webhook_config_error() is None


async def test_start_without_token_does_nothing(session, monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "")
    await tg_bot.start()
    assert session.calls == []
    await tg_bot.stop()
