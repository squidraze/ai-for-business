"""Request / tool-argument models of Google Sheets: the validation boundary.

Every value from outside (query and path params of the router, AI tool arguments, the OAuth callback)
goes through these rules before anything reaches Google. Field errors are `PydanticCustomError(<code>)`;
the 422 handler turns them into `fields[<name>] = <code>` (app/lib/errors.py), the tools turn them into
text for the model (tools.py). The mobile app mirrors the limits in `google_sheets.validation.ts`.

Limits (Google, checked 2026-11-30):
- spreadsheet id: Drive file id, `[A-Za-z0-9_-]` — it goes into the URL path, so the pattern is strict.
- a cell holds at most 50 000 characters (https://support.google.com/docs/answer/37603).
- the API recommends request payloads of at most ~2 MB
  (https://developers.google.com/workspace/sheets/api/limits).
- columns go up to ZZZ (18 278), a spreadsheet up to 10 million cells, so row numbers have ≤ 8 digits.
- tab names: Google publishes no character list; the UI caps them at 100 characters. Names of *existing*
  tabs are accepted as Google stores them (no control characters); names *we create* also avoid
  `[ ] * ? / \\ :`, which break export to Excel and formulas that reference the tab.
"""

from __future__ import annotations

import math
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from pydantic_core import PydanticCustomError

from app.integrations.errors import register_field_messages
from app.lib.errors import FIELD_MESSAGES

# --------------------------------------------------------------------------- limits

SPREADSHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
SHEET_TITLE_MAX = 100
SHEET_TITLE_FORBIDDEN = set("[]*?/\\:")
TITLE_MAX = 255
SPREADSHEET_NAME_MAX = 255
RANGE_MAX = 300
QUERY_MAX = 200
PAGE_SIZE_MAX = 100
PAGE_TOKEN_MAX = 2048
READ_ROWS_MAX = 500
PREVIEW_ROWS_MAX = 200
WRITE_ROWS_MAX = 1000
WRITE_COLS_MAX = 200
CELL_CHARS_MAX = 50_000
PAYLOAD_CHARS_MAX = 2_000_000
OAUTH_CODE_MAX = 2048
OAUTH_STATE_MAX = 2048
OAUTH_ERROR_MAX = 64

VALUE_INPUT_OPTIONS = ("RAW", "USER_ENTERED")

register_field_messages({
    "google_sheets_invalid_spreadsheet_id": "This is not a Google Sheets spreadsheet id",
    "google_sheets_invalid_range": "Use A1 notation, e.g. Sheet1!A1:D20 or 'Sales 2026'!A:C",
    "google_sheets_r1c1_not_supported": "R1C1 notation is not supported, use A1 notation (Sheet1!A1:D20)",
    "google_sheets_invalid_sheet_title": "A tab name can't contain [ ] * ? / \\ :",
    "google_sheets_invalid_rows": "Rows must be a list of rows, each a list of cell values",
    "google_sheets_empty_rows": "There are no rows to write",
    "google_sheets_too_many_rows": f"At most {WRITE_ROWS_MAX} rows per call",
    "google_sheets_too_many_columns": f"At most {WRITE_COLS_MAX} cells per row",
    "google_sheets_invalid_cell": "A cell must be text, a number, true/false or empty",
    "google_sheets_cell_too_long": f"A cell holds at most {CELL_CHARS_MAX} characters",
    "google_sheets_payload_too_large": "Too much data for one call, split it into several",
    "google_sheets_invalid_value_input": "value_input must be RAW or USER_ENTERED",
    "google_sheets_invalid_page_token": "Invalid page token",
})

# C0 controls and DEL; tabs/newlines are allowed only inside cell text
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_CELL_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PAGE_TOKEN_RE = re.compile(r"^[\x21-\x7e]+$")


def fail(code: str, field: str | None = None) -> PydanticCustomError:
    return PydanticCustomError(code, FIELD_MESSAGES.get(code, code), {"field": field} if field else None)


def _text(v: Any) -> str:
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid")
    return v.strip()


def _bounded(v: Any, max_len: int, *, required: bool = True) -> str:
    v = _text(v)
    if not v and required:
        raise fail("required")
    if len(v) > max_len:
        raise fail("too_long")
    if _CONTROL.search(v):
        raise fail("control_chars")
    return v


# --------------------------------------------------------------------------- single values


def check_spreadsheet_id(v: Any) -> str:
    v = _text(v)
    if not v:
        raise fail("required")
    if not SPREADSHEET_ID_RE.match(v):
        raise fail("google_sheets_invalid_spreadsheet_id")
    return v


def check_sheet_name(v: Any) -> str:
    """The title of an existing tab, as Google stores it."""
    return _bounded(v, SHEET_TITLE_MAX)


def check_new_sheet_title(v: Any) -> str:
    """A tab name we create: also without the characters that break export and references."""
    v = check_sheet_name(v)
    if any(ch in SHEET_TITLE_FORBIDDEN for ch in v) or v.startswith("'") or v.endswith("'"):
        raise fail("google_sheets_invalid_sheet_title")
    return v


def check_title(v: Any) -> str:
    return _bounded(v, TITLE_MAX)


def check_spreadsheet_name(v: Any) -> str:
    return _bounded(v, SPREADSHEET_NAME_MAX, required=False)


def check_query(v: Any) -> str:
    return _bounded(v, QUERY_MAX, required=False)


def check_page_token(v: Any) -> str:
    v = _text(v)
    if not v:
        return v
    if len(v) > PAGE_TOKEN_MAX:
        raise fail("too_long")
    if not _PAGE_TOKEN_RE.match(v):
        raise fail("google_sheets_invalid_page_token")
    return v


def check_value_input(v: Any) -> str:
    if not isinstance(v, str) or v.strip().upper() not in VALUE_INPUT_OPTIONS:
        raise fail("google_sheets_invalid_value_input")
    return v.strip().upper()


# --------------------------------------------------------------------------- A1 ranges

_COL = r"\$?[A-Za-z]{1,3}"
_ROW = r"\$?[1-9]\d{0,7}"
_REF = rf"(?:{_COL}{_ROW}|{_COL}|{_ROW})"
_CELLS_RE = re.compile(rf"^{_REF}(?::{_REF})?$")
_CELL_RE = re.compile(rf"^{_COL}{_ROW}$")
_R1C1_RE = re.compile(r"^R(?:\[-?\d+\]|\d*)C(?:\[-?\d+\]|\d*)(?::R(?:\[-?\d+\]|\d*)C(?:\[-?\d+\]|\d*))?$", re.I)
_QUOTED_RE = re.compile(r"^'((?:[^']|'')+)'(?:!(.*))?$", re.S)
_PLAIN_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _check_cells(cells: str) -> None:
    """The part after `!`: a cell (B2) or a range (A1:C5, A:C, 1:20, A2:C). A lone column (A) or row (5)
    without `:` is not a range."""
    if _R1C1_RE.match(cells) and not _CELLS_RE.match(cells):
        raise fail("google_sheets_r1c1_not_supported")
    if not _CELLS_RE.match(cells) or (":" not in cells and not _CELL_RE.match(cells)):
        raise fail("google_sheets_invalid_range")


def check_range(v: Any) -> str:
    """A1 notation: `'Sales 2026'!A1:F50`, `Sheet1!B2`, `Sheet1` (whole tab), `A1:C5` (first tab).
    Unquoted tab names with spaces or symbols before `!` are quoted (`Sales 2026!A1` → `'Sales 2026'!A1`).
    R1C1 notation is rejected. Returns the normalised range."""
    v = _text(v)
    if not v:
        raise fail("required")
    if len(v) > RANGE_MAX:
        raise fail("too_long")
    if _CONTROL.search(v):
        raise fail("control_chars")
    if v.startswith("'"):
        m = _QUOTED_RE.match(v)
        if not m:
            raise fail("google_sheets_invalid_range")
        name, cells = m.group(1).replace("''", "'"), m.group(2)
        if not name.strip() or len(name) > SHEET_TITLE_MAX:
            raise fail("google_sheets_invalid_range")
        if cells is not None:
            _check_cells(cells)
        return v
    if "!" in v:
        name, cells = v.rsplit("!", 1)
        name = name.strip()
        if not name or "'" in name or "!" in name or len(name) > SHEET_TITLE_MAX:
            raise fail("google_sheets_invalid_range")
        _check_cells(cells.strip())
        prefix = name if _PLAIN_NAME_RE.match(name) else "'" + name + "'"
        return f"{prefix}!{cells.strip()}"
    if _CELLS_RE.match(v) and (":" in v or _CELL_RE.match(v)):
        return v  # cells of the first tab
    if _R1C1_RE.match(v):
        raise fail("google_sheets_r1c1_not_supported")
    if len(v) > SHEET_TITLE_MAX:
        raise fail("google_sheets_invalid_range")
    return v  # a bare tab name (or a named range); the client quotes it


# --------------------------------------------------------------------------- rows


def check_rows(v: Any) -> list[list[Any]]:
    """A list (1..WRITE_ROWS_MAX) of lists (≤ WRITE_COLS_MAX) of str / number / bool / null cells."""
    if v is None:
        raise fail("required")
    if not isinstance(v, list):
        raise fail("google_sheets_invalid_rows")
    if not v:
        raise fail("google_sheets_empty_rows")
    if len(v) > WRITE_ROWS_MAX:
        raise fail("google_sheets_too_many_rows")
    total = 0
    out: list[list[Any]] = []
    for row in v:
        if not isinstance(row, list):
            raise fail("google_sheets_invalid_rows")
        if len(row) > WRITE_COLS_MAX:
            raise fail("google_sheets_too_many_columns")
        cells: list[Any] = []
        for c in row:
            if c is None or isinstance(c, bool):
                pass
            elif isinstance(c, (int, float)):
                if isinstance(c, float) and not math.isfinite(c):
                    raise fail("google_sheets_invalid_cell")
                total += len(str(c))
            elif isinstance(c, str):
                if len(c) > CELL_CHARS_MAX:
                    raise fail("google_sheets_cell_too_long")
                if _CELL_CONTROL.search(c):
                    raise fail("control_chars")
                total += len(c)
            else:
                raise fail("google_sheets_invalid_cell")
            cells.append(c)
        out.append(cells)
        if total > PAYLOAD_CHARS_MAX:
            raise fail("google_sheets_payload_too_large")
    return out


FORMULA_PREFIXES = ("=", "+", "-", "@")
# formulas that fetch from / send to the internet, or render links: the classic injection payloads
NETWORK_FORMULAS = ("IMPORTXML", "IMPORTHTML", "IMPORTDATA", "IMPORTFEED", "IMPORTRANGE", "IMAGE", "HYPERLINK")


def formula_cells(rows: Any) -> tuple[int, list[str]]:
    """(cells that Sheets would evaluate as a formula in USER_ENTERED mode, network functions used)."""
    count, found = 0, []
    if not isinstance(rows, list):
        return 0, []
    for row in rows:
        for c in row if isinstance(row, list) else [row]:
            if isinstance(c, str) and c.lstrip().startswith("="):
                count += 1
                upper = c.upper()
                found += [f for f in NETWORK_FORMULAS if f + "(" in upper.replace(" ", "") and f not in found]
    return count, found


# --------------------------------------------------------------------------- annotated types

SpreadsheetId = Annotated[str, BeforeValidator(check_spreadsheet_id)]
SheetName = Annotated[str, BeforeValidator(check_sheet_name)]
NewSheetTitle = Annotated[str, BeforeValidator(check_new_sheet_title)]
Title = Annotated[str, BeforeValidator(check_title)]
SpreadsheetName = Annotated[str, BeforeValidator(check_spreadsheet_name)]
A1Range = Annotated[str, BeforeValidator(check_range)]
SearchQuery = Annotated[str, BeforeValidator(check_query)]
PageToken = Annotated[str, BeforeValidator(check_page_token)]
Rows = Annotated[list[list[Any]], BeforeValidator(check_rows)]
# create: rows are optional, an empty list means "no rows"
OptionalRows = Annotated[list[list[Any]] | None, BeforeValidator(lambda v: None if v is None or v == [] else check_rows(v))]
ValueInput = Annotated[Literal["RAW", "USER_ENTERED"], BeforeValidator(check_value_input)]


def _int_in(lo: int, hi: int):
    def check(v: Any) -> int:
        # bools are ints in Python; "5" from a query string is fine, 5.5 / "x" are not
        if isinstance(v, bool):
            raise fail("invalid")
        if isinstance(v, str):
            if not re.fullmatch(r"\s*-?\d{1,9}\s*", v):
                raise fail("invalid")
            v = int(v)
        if isinstance(v, float):
            if not v.is_integer():
                raise fail("invalid")
            v = int(v)
        if not isinstance(v, int):
            raise fail("invalid")
        if not lo <= v <= hi:
            raise fail("out_of_range")
        return v
    return BeforeValidator(check)


PageSize = Annotated[int, _int_in(1, PAGE_SIZE_MAX)]
ReadRows = Annotated[int, _int_in(1, READ_ROWS_MAX)]
PreviewRows = Annotated[int, _int_in(1, PREVIEW_ROWS_MAX)]

_STRICT = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --------------------------------------------------------------------------- router models


class ListQuery(BaseModel):
    model_config = _STRICT
    q: SearchQuery | None = None
    page_token: PageToken | None = None
    page_size: PageSize = 30


class PreviewQuery(BaseModel):
    model_config = _STRICT
    sheet: SheetName
    rows: PreviewRows = 50


class CallbackParams(BaseModel):
    """What Google appends to the redirect URI. Not a 422: the callback renders a page either way."""
    model_config = ConfigDict(extra="ignore")
    code: Annotated[str, Field(max_length=OAUTH_CODE_MAX, pattern=r"^[A-Za-z0-9/_\-.~+]+$")] | None = None
    state: Annotated[str, Field(max_length=OAUTH_STATE_MAX, pattern=r"^[A-Za-z0-9_\-.]+$")] | None = None
    error: Annotated[str, Field(max_length=OAUTH_ERROR_MAX, pattern=r"^[A-Za-z0-9_.\-]+$")] | None = None


# --------------------------------------------------------------------------- tool argument models


class ListArgs(BaseModel):
    model_config = _STRICT
    query: SearchQuery | None = None
    page_size: PageSize = 30
    page_token: PageToken | None = None


class GetArgs(BaseModel):
    model_config = _STRICT
    spreadsheet_id: SpreadsheetId


class ReadArgs(BaseModel):
    model_config = _STRICT
    spreadsheet_id: SpreadsheetId
    range: A1Range
    max_rows: ReadRows = 100


class WriteArgs(BaseModel):
    """sheets_append_rows / sheets_update_range. RAW unless the model opts in to USER_ENTERED."""
    model_config = _STRICT
    spreadsheet_id: SpreadsheetId
    spreadsheet_name: SpreadsheetName | None = None
    range: A1Range
    rows: Rows
    value_input: ValueInput = "RAW"


class CreateArgs(BaseModel):
    model_config = _STRICT
    title: Title
    sheet_title: NewSheetTitle | None = None
    rows: OptionalRows = None
    value_input: ValueInput = "RAW"


# --------------------------------------------------------------------------- responses


class AuthUrlOut(BaseModel):
    url: str


class AccountOut(BaseModel):
    email: str | None = None
