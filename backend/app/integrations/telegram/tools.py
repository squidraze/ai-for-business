"""AI tools over the Telegram account. Sending is gated: the user approves it first.

Arguments come from the model and are checked by the models in schemas.py before any call; a bad
argument comes back to the model as text ("Invalid arguments — chat: ..."), never as a provider call."""

from app.ai.tools import Tool, fn_schema
from app.integrations.base import make_tool_validator
from app.integrations.telegram import client as tg
from app.integrations.telegram.client import ID
from app.integrations.telegram.schemas import (
    ListChatsArgs,
    ReadMessagesArgs,
    SearchMessagesArgs,
    SendMessageArgs,
    tool_args,
)


async def _get_me(uid: int, a: dict):
    return await tg.get_me(uid)


async def _list_chats(uid: int, a: dict):
    args = tool_args(ListChatsArgs, a)
    return await tg.list_dialogs(uid, limit=args.limit, query=args.query or None)


async def _read_messages(uid: int, a: dict):
    args = tool_args(ReadMessagesArgs, a, required=("chat",))
    return await tg.get_messages(uid, args.chat, limit=args.limit, offset_id=args.offset_id)


async def _search_messages(uid: int, a: dict):
    args = tool_args(SearchMessagesArgs, a, required=("query",))
    return await tg.search_messages(uid, args.query, chat_id=args.chat, limit=args.limit)


async def _send_message(uid: int, a: dict):
    args = tool_args(SendMessageArgs, a, required=("chat", "text"))
    return await tg.send_message(uid, args.chat, args.text, reply_to_id=args.reply_to_id)


# Tool.validate: the same checks as the impl, run before the approval card is built.
# `_validator(Model, ("chat", "text"))` — the extra argument is tool_args' `required`.
_validator = make_tool_validator(tool_args, exclude_none=True)


def _sum_send(a: dict) -> tuple[str, str]:
    return (f"Send a Telegram message to {a.get('chat', '?')}", str(a.get("text", "")))


CHAT_PARAM = {
    "type": "string",
    "description": "Chat id (numeric, from telegram_list_chats), @username, or a fragment of the chat title.",
}

TOOLS: list[Tool] = [
    Tool(ID, fn_schema("telegram_get_me", "Get the user's own Telegram account (name, username, phone).", {}, []), _get_me),
    Tool(
        ID,
        fn_schema(
            "telegram_list_chats",
            "List the user's Telegram chats (dialogs), most recent first, with unread counts and the last message. "
            "Use `query` to filter by chat title.",
            {
                "query": {"type": "string", "description": "Optional title filter (up to 128 characters)."},
                "limit": {"type": "integer", "description": "How many chats (default 30, max 100)."},
            },
            [],
        ),
        _list_chats,
    ),
    Tool(
        ID,
        fn_schema(
            "telegram_read_messages",
            "Read recent messages of one Telegram chat, newest first.",
            {
                "chat": CHAT_PARAM,
                "limit": {"type": "integer", "description": "How many messages (default 30, max 200)."},
                "offset_id": {"type": "integer", "description": "Return messages older than this message id (paging)."},
            },
            ["chat"],
        ),
        _read_messages,
    ),
    Tool(
        ID,
        fn_schema(
            "telegram_search_messages",
            "Search Telegram messages by text, across all chats or within one chat.",
            {
                "query": {"type": "string", "description": "Text to search for (up to 256 characters)."},
                "chat": {**CHAT_PARAM, "description": "Optional: limit the search to this chat."},
                "limit": {"type": "integer", "description": "Max results (default 30, max 100)."},
            },
            ["query"],
        ),
        _search_messages,
    ),
    Tool(
        ID,
        fn_schema(
            "telegram_send_message",
            "Send a Telegram message on the user's behalf. The user is asked to approve it before it is sent.",
            {
                "chat": CHAT_PARAM,
                "text": {"type": "string", "description": "Message text, at most 4096 characters."},
                "reply_to_id": {"type": "integer", "description": "Optional id of a message to reply to."},
            },
            ["chat", "text"],
        ),
        _send_message,
        gated=True,
        summarize=_sum_send,
        validate=_validator(SendMessageArgs, ("chat", "text")),
    ),
]
