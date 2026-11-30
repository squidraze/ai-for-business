"""AI tools over Google Sheets. Appending, updating and creating are gated: the user approves them first."""

from typing import Any

from app.ai.tools import Tool, fn_schema
from app.integrations.google_sheets import client as gs
from app.integrations.google_sheets.client import ID

SUMMARY_ROWS = 10
SUMMARY_CELL = 40
SUMMARY_LINE = 200


async def _list(uid: int, a: dict):
    res = await gs.list_spreadsheets(uid, q=a.get("query") or None, page_token=a.get("page_token") or None,
                                     page_size=int(a.get("page_size") or 30))
    if not res["items"]:
        return (f"No spreadsheets named like '{a['query']}' were found." if a.get("query")
                else "The user has no Google Sheets spreadsheets.")
    return res


async def _get(uid: int, a: dict):
    return await gs.get_spreadsheet(uid, str(a["spreadsheet_id"]))


async def _read(uid: int, a: dict):
    res = await gs.read_range(uid, str(a["spreadsheet_id"]), str(a["range"]), max_rows=int(a.get("max_rows") or 100))
    if not res["items"]:
        return f"The range {res['range']} is empty (no values)."
    return res


async def _append(uid: int, a: dict):
    return await gs.append_rows(uid, str(a["spreadsheet_id"]), str(a["range"]), a["rows"], a.get("value_input"))


async def _update(uid: int, a: dict):
    return await gs.update_range(uid, str(a["spreadsheet_id"]), str(a["range"]), a["rows"], a.get("value_input"))


async def _create(uid: int, a: dict):
    return await gs.create_spreadsheet(uid, str(a["title"]), a.get("sheet_title"), a.get("rows") or None,
                                       a.get("value_input"))


# --------------------------------------------------------------------------- approval card


def _clip(s: Any, n: int) -> str:
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _rows_preview(rows: Any) -> list[str]:
    if not isinstance(rows, list) or not rows:
        return ["(no rows)"]
    lines = []
    for row in rows[:SUMMARY_ROWS]:
        cells = row if isinstance(row, list) else [row]
        lines.append(_clip(" | ".join(_clip(c, SUMMARY_CELL) for c in cells), SUMMARY_LINE))
    if len(rows) > SUMMARY_ROWS:
        lines.append(f"… and {len(rows) - SUMMARY_ROWS} more rows")
    return lines


def _spreadsheet_line(a: dict) -> str:
    sid = a.get("spreadsheet_id", "")
    name = a.get("spreadsheet_name")
    # the id is the truth; the name is what the model says it is
    return f"Spreadsheet: {_clip(name, 80)} ({sid})" if name else f"Spreadsheet: {sid}"


def _count(rows: Any) -> int:
    return len(rows) if isinstance(rows, list) else 0


def _sum_append(a: dict) -> tuple[str, str]:
    lines = [_spreadsheet_line(a), f"Range: {a.get('range', '')}", f"Rows to add ({_count(a.get('rows'))}):"]
    return ("Add rows to Google Sheets", "\n".join(lines + _rows_preview(a.get("rows"))))


def _sum_update(a: dict) -> tuple[str, str]:
    lines = [_spreadsheet_line(a), f"Range (overwritten): {a.get('range', '')}",
             f"New values ({_count(a.get('rows'))} rows):"]
    return ("Edit cells in Google Sheets", "\n".join(lines + _rows_preview(a.get("rows"))))


def _sum_create(a: dict) -> tuple[str, str]:
    lines = [f"Title: {_clip(a.get('title'), 120)}", f"Tab: {a.get('sheet_title') or 'Sheet1'}"]
    if a.get("rows"):
        lines.append(f"Rows ({_count(a.get('rows'))}):")
        lines += _rows_preview(a.get("rows"))
    return ("Create a Google Sheets spreadsheet", "\n".join(lines))


# --------------------------------------------------------------------------- schemas

_ROWS = {
    "type": "array",
    "description": "Rows, each an array of cell values, e.g. [[\"Date\",\"Client\",\"Amount\"],[\"2026-11-30\",\"Ali\",\"150000\"]]. "
                   "Numbers and dates may be given as strings: they are parsed like typed in the Sheets UI.",
    "items": {"type": "array", "items": {"type": "string"}},
}
_VALUE_INPUT = {
    "type": "string",
    "enum": ["USER_ENTERED", "RAW"],
    "description": "USER_ENTERED (default) parses numbers, dates and formulas; RAW stores the text as is.",
}
_SPREADSHEET_NAME = {"type": "string", "description": "The spreadsheet's title, shown to the user on the approval card."}

TOOLS: list[Tool] = [
    Tool(ID, fn_schema(
        "sheets_list_spreadsheets",
        "List the user's Google Sheets spreadsheets (own and shared), most recently modified first; "
        "optionally only those whose name contains `query`.",
        {"query": {"type": "string", "description": "Text contained in the spreadsheet name."},
         "page_size": {"type": "integer", "description": "Default 30, max 100."},
         "page_token": {"type": "string", "description": "next_page_token of the previous call."}}, []),
        _list),
    Tool(ID, fn_schema(
        "sheets_get_spreadsheet",
        "Get a spreadsheet's title, link and its tabs (sheet titles with row/column counts). "
        "Call it before reading, to know the tab names.",
        {"spreadsheet_id": {"type": "string", "description": "Id from sheets_list_spreadsheets."}}, ["spreadsheet_id"]),
        _get),
    Tool(ID, fn_schema(
        "sheets_read_range",
        "Read cell values (as displayed) from a range in A1 notation: 'Sheet1!A1:F50', 'Sheet1' (whole tab), "
        "'Sheet1!1:20' (first 20 rows). Quote tab names with spaces: \"'Sales 2026'!A:D\". "
        "Long results are trimmed; `truncated` says so.",
        {"spreadsheet_id": {"type": "string"},
         "range": {"type": "string", "description": "A1 range."},
         "max_rows": {"type": "integer", "description": "Default 100, max 500."}}, ["spreadsheet_id", "range"]),
        _read),
    Tool(ID, fn_schema(
        "sheets_append_rows",
        "Append rows after the last filled row of a table in a spreadsheet (range can be just the tab name). "
        "The user is asked to approve it first.",
        {"spreadsheet_id": {"type": "string"}, "spreadsheet_name": _SPREADSHEET_NAME,
         "range": {"type": "string", "description": "Tab name or A1 range of the table, e.g. 'Orders' or 'Orders!A1:E1'."},
         "rows": _ROWS, "value_input": _VALUE_INPUT}, ["spreadsheet_id", "range", "rows"]),
        _append, gated=True, summarize=_sum_append),
    Tool(ID, fn_schema(
        "sheets_update_range",
        "Overwrite cells starting at the top-left cell of an A1 range (existing values there are replaced). "
        "The user is asked to approve it first.",
        {"spreadsheet_id": {"type": "string"}, "spreadsheet_name": _SPREADSHEET_NAME,
         "range": {"type": "string", "description": "A1 range, e.g. 'Sheet1!B2:D4' or 'Sheet1!B2'."},
         "rows": _ROWS, "value_input": _VALUE_INPUT}, ["spreadsheet_id", "range", "rows"]),
        _update, gated=True, summarize=_sum_update),
    Tool(ID, fn_schema(
        "sheets_create_spreadsheet",
        "Create a new spreadsheet in the user's Google Drive, optionally filled with rows from A1 "
        "(good for 'make a report as a table'). Returns its link. The user is asked to approve it first.",
        {"title": {"type": "string"},
         "sheet_title": {"type": "string", "description": "Name of the first tab, default Sheet1."},
         "rows": _ROWS, "value_input": _VALUE_INPUT}, ["title"]),
        _create, gated=True, summarize=_sum_create),
]
