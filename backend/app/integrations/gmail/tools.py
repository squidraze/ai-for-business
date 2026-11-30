"""AI tools over Gmail. Sending and replying are gated: the user approves them first."""

from app.ai.tools import Tool, fn_schema
from app.integrations.gmail import client as gm
from app.integrations.gmail.client import ID
from app.integrations.gmail.schemas import (
    ID_PATTERN,
    MAX_RESULTS_MAX,
    QUERY_MAX,
    RECIPIENTS_MAX,
    SUBJECT_MAX,
    ListThreadsToolIn,
    ReplyToolIn,
    SendEmailIn,
    ThreadIdIn,
    tool_args,
)

# The model writes these arguments: each tool validates them with the API's own schema
# first (`validate=`, run by the runner before the approval card and by execute before the
# call), and a bad value comes back to the model as text without calling Gmail. The impls
# validate once more, so a direct call can't skip the rules; normalised args pass unchanged.


def _validator(model):
    def validate(args: dict) -> dict:
        return tool_args(model, args).model_dump(exclude_none=True)

    return validate


async def _list_threads(uid: int, a: dict):
    args = tool_args(ListThreadsToolIn, a)
    return await gm.list_threads(
        uid,
        q=args.query,
        max_results=args.max_results,
        page_token=args.page_token,
        label=args.label or ("INBOX" if not args.query else None),
    )


async def _read_thread(uid: int, a: dict):
    args = tool_args(ThreadIdIn, a)
    return await gm.get_thread(uid, args.thread_id)


async def _send_email(uid: int, a: dict):
    args = tool_args(SendEmailIn, a)
    return await gm.send_email(uid, args.to, args.subject, args.body, cc=args.cc or None, bcc=args.bcc or None)


async def _reply(uid: int, a: dict):
    args = tool_args(ReplyToolIn, a)
    return await gm.reply(uid, args.thread_id, args.body)


def _addrs(v) -> str:
    return ", ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v)


def _sum_send(a: dict) -> tuple[str, str]:
    lines = [f"To: {_addrs(a.get('to', ''))}"]
    if a.get("cc"):
        lines.append(f"Cc: {_addrs(a['cc'])}")
    if a.get("bcc"):
        lines.append(f"Bcc: {_addrs(a['bcc'])}")
    lines.append(f"Subject: {a.get('subject', '')}")
    lines.append("")
    lines.append(str(a.get("body", "")))
    return ("Send an email", "\n".join(lines))


def _sum_reply(a: dict) -> tuple[str, str]:
    return ("Reply to an email thread", f"Thread: {a.get('thread_id', '')}\n\n{a.get('body', '')}")


TOOLS: list[Tool] = [
    Tool(
        ID,
        fn_schema(
            "gmail_list_threads",
            "List or search the user's Gmail threads, newest first. `query` accepts full Gmail search syntax "
            "(e.g. 'from:bob is:unread newer_than:7d', 'subject:invoice'). Without a query lists the inbox.",
            {
                "query": {"type": "string", "maxLength": QUERY_MAX, "description": "Gmail search query."},
                "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_RESULTS_MAX,
                                "description": f"Default 15, max {MAX_RESULTS_MAX}."},
                "label": {"type": "string", "description": "Label id, e.g. INBOX, SENT, STARRED. Defaults to INBOX when no query."},
                "page_token": {"type": "string", "description": "Paging token from a previous call."},
            },
            [],
        ),
        _list_threads,
        validate=_validator(ListThreadsToolIn),
    ),
    Tool(
        ID,
        fn_schema(
            "gmail_read_thread",
            "Read every message of one Gmail thread (headers and plain-text bodies).",
            {"thread_id": {"type": "string", "pattern": ID_PATTERN,
                           "description": "Thread id (hex) from gmail_list_threads."}},
            ["thread_id"],
        ),
        _read_thread,
        validate=_validator(ThreadIdIn),
    ),
    Tool(
        ID,
        fn_schema(
            "gmail_send_email",
            "Send a new email from the user's Gmail. The user is asked to approve it before it is sent.",
            {
                "to": {"type": "string", "description": "Recipient address(es), comma-separated "
                       f"(at most {RECIPIENTS_MAX} recipients in to + cc + bcc together)."},
                "subject": {"type": "string", "maxLength": SUBJECT_MAX, "description": "One line, no line breaks."},
                "body": {"type": "string", "description": "Plain-text body, not empty."},
                "cc": {"type": "string", "description": "Optional Cc address(es), comma-separated."},
                "bcc": {"type": "string", "description": "Optional Bcc address(es), comma-separated."},
            },
            ["to", "subject", "body"],
        ),
        _send_email,
        validate=_validator(SendEmailIn),
        gated=True,
        summarize=_sum_send,
    ),
    Tool(
        ID,
        fn_schema(
            "gmail_reply",
            "Reply in an existing Gmail thread (to the last sender). The user is asked to approve it before it is sent.",
            {
                "thread_id": {"type": "string", "pattern": ID_PATTERN, "description": "Thread id (hex)."},
                "body": {"type": "string", "description": "Plain-text reply body, not empty."},
            },
            ["thread_id", "body"],
        ),
        _reply,
        validate=_validator(ReplyToolIn),
        gated=True,
        summarize=_sum_reply,
    ),
]
