"""AI tools over Google Sheets. Appending, updating and creating are gated: the user approves them first."""

from typing import Any

from pydantic import BaseModel, ValidationError

from app.ai.tools import Tool, fn_schema
from app.integrations.errors import IntegrationError
from app.integrations.google_sheets import client as gs
from app.integrations.google_sheets import schemas as sc
from app.integrations.google_sheets.client import ID

SUMMARY_ROWS = 10
SUMMARY_CELL = 40
SUMMARY_LINE = 200


def _field(err: dict) -> str:
    ctx_field = (err.get("ctx") or {}).get("field")
    if ctx_field:
        return str(ctx_field)
    loc = [str(p) for p in err.get("loc", ()) if isinstance(p, str)]
    return loc[0] if loc else "arguments"


def _error_text(e: ValidationError) -> str:
    parts = []
    for err in e.errors()[:5]:
        if err.get("type") == "missing":
            msg = "missing required argument"
        elif err.get("type") == "extra_forbidden":
            msg = "unknown argument"
        else:
            msg = err.get("msg") or "invalid value"
        parts.append(f"{_field(err)}: {msg}")
    return "; ".join(parts)


def parse_args(model: type[BaseModel], a: Any) -> Any:
    """The model's arguments through the same rules as the API. A failure is text for the model
    (an IntegrationError), never a call to Google."""
    try:
        return model.model_validate(a if isinstance(a, dict) else {})
    except ValidationError as e:
        raise IntegrationError(400, f"{ID}_invalid_request", _error_text(e)) from e


def _validator(model: type[BaseModel]):
    """`Tool(validate=...)`: the runner checks the args before the approval card (invalid args never make a
    card) and again before the call; the card and the call then see the normalised values (trimmed id,
    quoted tab name, RAW by default)."""
    def validate(a: dict) -> dict:
        return parse_args(model, a).model_dump(exclude_none=True)
    return validate


async def _list(uid: int, a: dict):
    p = parse_args(sc.ListArgs, a)
    res = await gs.list_spreadsheets(uid, q=p.query or None, page_token=p.page_token or None, page_size=p.page_size)
    if not res["items"]:
        return (f"No spreadsheets named like '{p.query}' were found." if p.query
                else "The user has no Google Sheets spreadsheets.")
    return res


async def _get(uid: int, a: dict):
    p = parse_args(sc.GetArgs, a)
    return await gs.get_spreadsheet(uid, p.spreadsheet_id)


async def _read(uid: int, a: dict):
    p = parse_args(sc.ReadArgs, a)
    res = await gs.read_range(uid, p.spreadsheet_id, p.range, max_rows=p.max_rows)
    if not res["items"]:
        return f"The range {res['range']} is empty (no values)."
    return res


async def _append(uid: int, a: dict):
    p = parse_args(sc.WriteArgs, a)
    return await gs.append_rows(uid, p.spreadsheet_id, p.range, p.rows, p.value_input)


async def _update(uid: int, a: dict):
    p = parse_args(sc.WriteArgs, a)
    return await gs.update_range(uid, p.spreadsheet_id, p.range, p.rows, p.value_input)


async def _create(uid: int, a: dict):
    p = parse_args(sc.CreateArgs, a)
    return await gs.create_spreadsheet(uid, p.title, p.sheet_title, p.rows or None, p.value_input)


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
    sid = _clip(sid, 110)
    return f"Spreadsheet: {_clip(name, 80)} ({sid})" if name else f"Spreadsheet: {sid}"


def _count(rows: Any) -> int:
    return len(rows) if isinstance(rows, list) else 0


def _mode(a: dict) -> str:
    raw = a.get("value_input")
    return str(raw).strip().upper() if isinstance(raw, str) and raw.strip() else "RAW"


def _mode_lines(a: dict) -> list[str]:
    """How the values are written; USER_ENTERED evaluates formulas, so the card says which."""
    mode = _mode(a)
    if mode != "USER_ENTERED":
        return [f"Mode: {_clip(mode, 20)} (stored as given, formulas are not run)"]
    lines = ["Mode: USER_ENTERED (numbers, dates and formulas are interpreted)"]
    count, network = sc.formula_cells(a.get("rows"))
    if count:
        lines.append(f"Warning: {count} cell(s) contain formulas that will run in the spreadsheet")
    if network:
        lines.append(f"Warning: formulas reach the internet or add links: {', '.join(network)}")
    return lines


def _invalid_line(model: type[BaseModel], a: dict) -> list[str]:
    """The card says up front when the call will be refused, instead of after the approval."""
    try:
        model.model_validate(a)
    except ValidationError as e:
        return [f"Invalid request, it will not run: {_clip(_error_text(e), SUMMARY_LINE)}"]
    return []


def _sum_append(a: dict) -> tuple[str, str]:
    lines = [_spreadsheet_line(a), f"Range: {_clip(a.get('range', ''), 120)}", *_mode_lines(a),
             f"Rows to add ({_count(a.get('rows'))}):"]
    lines += _rows_preview(a.get("rows")) + _invalid_line(sc.WriteArgs, a)
    return ("Add rows to Google Sheets", "\n".join(lines))


def _sum_update(a: dict) -> tuple[str, str]:
    lines = [_spreadsheet_line(a), f"Range (overwritten): {_clip(a.get('range', ''), 120)}", *_mode_lines(a),
             f"New values ({_count(a.get('rows'))} rows):"]
    lines += _rows_preview(a.get("rows")) + _invalid_line(sc.WriteArgs, a)
    return ("Edit cells in Google Sheets", "\n".join(lines))


def _sum_create(a: dict) -> tuple[str, str]:
    lines = [f"Title: {_clip(a.get('title'), 120)}", f"Tab: {_clip(a.get('sheet_title') or 'Sheet1', 100)}"]
    if a.get("rows"):
        lines += _mode_lines(a)
        lines.append(f"Rows ({_count(a.get('rows'))}):")
        lines += _rows_preview(a.get("rows"))
    lines += _invalid_line(sc.CreateArgs, a)
    return ("Create a Google Sheets spreadsheet", "\n".join(lines))


# --------------------------------------------------------------------------- schemas

_ROWS = {
    "type": "array",
    "description": f"Rows (1..{sc.WRITE_ROWS_MAX}), each an array of up to {sc.WRITE_COLS_MAX} cell values: "
                   "text, number, true/false or null, e.g. [[\"Date\",\"Client\",\"Amount\"],"
                   "[\"2026-11-30\",\"Ali\",150000]]. Give numbers as JSON numbers.",
    "items": {"type": "array",
              "items": {"type": "string", "description": "Cell: text; a JSON number, true/false or null also work."}},
}
_VALUE_INPUT = {
    "type": "string",
    "enum": ["RAW", "USER_ENTERED"],
    "description": "RAW (default) stores values as given: text starting with = stays text. Use USER_ENTERED only "
                   "when the user explicitly asked for formulas or for text to be parsed as dates/numbers; never "
                   "for text copied from messages, emails or other spreadsheets.",
}
_SPREADSHEET_NAME = {"type": "string",
                     "description": "The spreadsheet's title (up to 255 characters), shown to the user on the approval card."}
_SPREADSHEET_ID = {"type": "string",
                   "description": "Id from sheets_list_spreadsheets (20-100 letters, digits, - and _)."}

TOOLS: list[Tool] = [
    Tool(ID, fn_schema(
        "sheets_list_spreadsheets",
        "List the user's Google Sheets spreadsheets (own and shared), most recently modified first; "
        "optionally only those whose name contains `query`.",
        {"query": {"type": "string",
                   "description": f"Text contained in the spreadsheet name, up to {sc.QUERY_MAX} characters."},
         "page_size": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Default 30, 1..100."},
         "page_token": {"type": "string", "description": "next_page_token of the previous call."}}, []),
        _list, validate=_validator(sc.ListArgs)),
    Tool(ID, fn_schema(
        "sheets_get_spreadsheet",
        "Get a spreadsheet's title, link and its tabs (sheet titles with row/column counts). "
        "Call it before reading, to know the tab names.",
        {"spreadsheet_id": _SPREADSHEET_ID}, ["spreadsheet_id"]),
        _get, validate=_validator(sc.GetArgs)),
    Tool(ID, fn_schema(
        "sheets_read_range",
        "Read cell values (as displayed) from a range in A1 notation: 'Sheet1!A1:F50', 'Sheet1' (whole tab), "
        "'Sheet1!1:20' (first 20 rows). Quote tab names with spaces: \"'Sales 2026'!A:D\". "
        "Long results are trimmed; `truncated` says so.",
        {"spreadsheet_id": _SPREADSHEET_ID,
         "range": {"type": "string", "description": "A1 range (R1C1 is not supported)."},
         "max_rows": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Default 100, 1..500."}},
        ["spreadsheet_id", "range"]),
        _read, validate=_validator(sc.ReadArgs)),
    Tool(ID, fn_schema(
        "sheets_append_rows",
        "Append rows after the last filled row of a table in a spreadsheet (range can be just the tab name). "
        "The user is asked to approve it first.",
        {"spreadsheet_id": _SPREADSHEET_ID, "spreadsheet_name": _SPREADSHEET_NAME,
         "range": {"type": "string", "description": "Tab name or A1 range of the table, e.g. 'Orders' or 'Orders!A1:E1'."},
         "rows": _ROWS, "value_input": _VALUE_INPUT}, ["spreadsheet_id", "range", "rows"]),
        _append, gated=True, summarize=_sum_append, validate=_validator(sc.WriteArgs)),
    Tool(ID, fn_schema(
        "sheets_update_range",
        "Overwrite cells starting at the top-left cell of an A1 range (existing values there are replaced). "
        "The user is asked to approve it first.",
        {"spreadsheet_id": _SPREADSHEET_ID, "spreadsheet_name": _SPREADSHEET_NAME,
         "range": {"type": "string", "description": "A1 range, e.g. 'Sheet1!B2:D4' or 'Sheet1!B2'."},
         "rows": _ROWS, "value_input": _VALUE_INPUT}, ["spreadsheet_id", "range", "rows"]),
        _update, gated=True, summarize=_sum_update, validate=_validator(sc.WriteArgs)),
    Tool(ID, fn_schema(
        "sheets_create_spreadsheet",
        "Create a new spreadsheet in the user's Google Drive, optionally filled with rows from A1 "
        "(good for 'make a report as a table'). Returns its link. The user is asked to approve it first.",
        {"title": {"type": "string", "description": "1..255 characters."},
         "sheet_title": {"type": "string",
                         "description": "Name of the first tab (up to 100 characters), default Sheet1; without [ ] * ? / \\ :"},
         "rows": _ROWS, "value_input": _VALUE_INPUT}, ["title"]),
        _create, gated=True, summarize=_sum_create, validate=_validator(sc.CreateArgs)),
]
