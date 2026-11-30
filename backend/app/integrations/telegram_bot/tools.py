"""AI tools over the chats the Telegram Business bot has stored. Sending is gated: the user approves it first."""

from app.ai.tools import Tool, fn_schema
from app.integrations.telegram_bot import client
from app.integrations.telegram_bot.client import ID

NO_CHATS = "No chats yet: the bot only sees messages that arrive after it was connected."
NO_MATCHING_CHATS = "No chats match this filter."
NO_MESSAGES = "No messages in this chat yet (the bot only sees messages that arrive after it was connected)."
NO_FOUND = "No stored messages match this search (only messages since the bot was connected are searchable)."


def _int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


async def _list_chats(uid: int, a: dict):
    query = a.get("query") or None
    result = client.list_chats(uid, query=str(query) if query else None, limit=_int(a.get("limit"), 30))
    if not result["items"]:
        return NO_MATCHING_CHATS if query else NO_CHATS
    return result


async def _read_messages(uid: int, a: dict):
    chat = client.resolve_chat(uid, a["chat"])
    result = client.get_messages(uid, chat.chat_id, limit=_int(a.get("limit"), 30), before_id=_int(a.get("before_id")))
    if not result["items"]:
        return NO_MESSAGES
    return {"chat": {"id": str(chat.chat_id), "title": chat.title}, **result}


async def _search_messages(uid: int, a: dict):
    chat_id = client.resolve_chat(uid, a["chat"]).chat_id if a.get("chat") else None
    result = client.search_messages(uid, str(a["query"]), chat_id=chat_id, limit=_int(a.get("limit"), 30))
    if not result["items"]:
        return NO_FOUND
    return result


async def _send_message(uid: int, a: dict):
    chat = client.resolve_chat(uid, a["chat"])
    sent = await client.send_message(uid, chat.chat_id, str(a["text"]), reply_to_id=_int(a.get("reply_to_id")))
    return {"sent": True, "chat": chat.title, **sent}


def _sum_send(a: dict) -> tuple[str, str]:
    return (f"Reply in Telegram to {a.get('chat', '?')}", str(a.get("text", "")))


CHAT_PARAM = {
    "type": "string",
    "description": "Chat id (numeric, from telegram_bot_list_chats), @username, or a fragment of the chat title.",
}

TOOLS: list[Tool] = [
    Tool(
        ID,
        fn_schema(
            "telegram_bot_list_chats",
            "List the user's Telegram private chats seen by their Telegram Business bot, most recent first, "
            "with the last message, unread count and whether a reply is possible right now (can_reply).",
            {
                "query": {"type": "string", "description": "Optional filter by chat title or @username."},
                "limit": {"type": "integer", "description": "How many chats (default 30, max 100)."},
            },
            [],
        ),
        _list_chats,
    ),
    Tool(
        ID,
        fn_schema(
            "telegram_bot_read_messages",
            "Read messages of one Telegram chat, newest first. `out` = sent by the user, otherwise by the customer.",
            {
                "chat": CHAT_PARAM,
                "limit": {"type": "integer", "description": "How many messages (default 30, max 100)."},
                "before_id": {"type": "integer", "description": "Only messages older than this message id (paging)."},
            },
            ["chat"],
        ),
        _read_messages,
    ),
    Tool(
        ID,
        fn_schema(
            "telegram_bot_search_messages",
            "Search stored Telegram messages by text, across all chats or within one chat.",
            {
                "query": {"type": "string", "description": "Text to search for."},
                "chat": {**CHAT_PARAM, "description": "Optional: limit the search to this chat."},
                "limit": {"type": "integer", "description": "Max results (default 30)."},
            },
            ["query"],
        ),
        _search_messages,
    ),
    Tool(
        ID,
        fn_schema(
            "telegram_bot_send_message",
            "Reply in a Telegram private chat on the user's behalf (via their Telegram Business bot). Only possible "
            "when the customer wrote within the last 24 hours and the bot may reply (can_reply). The user is asked "
            "to approve the message before it is sent.",
            {
                "chat": CHAT_PARAM,
                "text": {"type": "string", "description": "Message text (plain text, up to 4096 characters)."},
                "reply_to_id": {"type": "integer", "description": "Optional id of a message to reply to."},
            },
            ["chat", "text"],
        ),
        _send_message,
        gated=True,
        summarize=_sum_send,
    ),
]
