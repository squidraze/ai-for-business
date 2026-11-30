"""Input validation at the boundary: router params, the OAuth callback and every AI tool argument.

Every invalid value is refused with a per-field code (422 `fields`, or text for the model) and makes no call
to Google: a catch-all respx route proves nothing went out.
"""

import json
import math

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.google_sheets import integration
from app.integrations.google_sheets import schemas as sc
from app.lib import google_oauth

from .conftest import SHEETS_API, SID, TOKEN_URL

BASE = "/api/v1/connectors/google_sheets"
TOOLS = {t.name: t for t in integration.tools}


@pytest.fixture
def google(respx_mock):
    """Catch-all for every Google host: `google.called` must stay False for refused input."""
    return respx_mock.route(host__regex=r".*\.googleapis\.com$").mock(return_value=httpx.Response(200, json={}))


def fields(r: httpx.Response) -> dict:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


# --------------------------------------------------------------------------- spreadsheet id (path)


@pytest.mark.parametrize("bad", [
    "a" * 19, "a" * 101, "abc", "1AbCdEfGhIjKlMnOpQrSt$", "1AbCdEfGhIjKlMnOpQrSt.Uv", "1AbCdEfGhIjKlMnOpQrSt Uv",
    "..%2F..%2F1AbCdEfGhIjKlMnOpQrStUv", "1AbCdEfGhIjKlMnOpQrSt%3Fx%3D1", "1AbCdEfGhIjKlMnOpQrSt%00",
])
async def test_bad_spreadsheet_id_is_422_without_calling_google(authed, connected, google, bad):
    checked = 0
    for path in (f"/spreadsheets/{bad}", f"/spreadsheets/{bad}/preview?sheet=S"):
        r = await authed.get(BASE + path)
        if r.status_code == 404:  # an encoded slash that the router does not even match
            continue
        assert fields(r) == {"spreadsheet_id": "google_sheets_invalid_spreadsheet_id"}
        checked += 1
    assert checked or "%2F" in bad  # traversal attempts are not routed at all
    assert not google.called


async def test_catch_all_fixture_sees_google_calls(connected, google):
    """Control for the `google` fixture: a valid call does reach it."""
    await ai_tools.execute(connected.id, "sheets_get_spreadsheet", {"spreadsheet_id": SID})
    assert google.called


@pytest.mark.parametrize("ok", ["a" * 20, "Z" * 100, "1-_" * 10])
async def test_spreadsheet_id_edges_pass(authed, connected, respx_mock, ok):
    respx_mock.get(f"{SHEETS_API}/{ok}").mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/spreadsheets/{ok}")
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- list query


@pytest.mark.parametrize(("params", "field", "code"), [
    ({"q": "x" * 201}, "q", "too_long"),
    ({"q": "Sales\x00"}, "q", "control_chars"),
    ({"q": "a\nb"}, "q", "control_chars"),
    ({"page_size": 0}, "page_size", "out_of_range"),
    ({"page_size": 101}, "page_size", "out_of_range"),
    ({"page_size": -5}, "page_size", "out_of_range"),
    ({"page_size": "x"}, "page_size", "invalid"),
    ({"page_size": "1.5"}, "page_size", "invalid"),
    ({"page_token": "tok en"}, "page_token", "google_sheets_invalid_page_token"),
    ({"page_token": "tök"}, "page_token", "google_sheets_invalid_page_token"),
    ({"page_token": "t" * 2049}, "page_token", "too_long"),
    ({"unknown": "1"}, "unknown", "invalid"),
])
async def test_list_query_rules(authed, connected, google, params, field, code):
    r = await authed.get(f"{BASE}/spreadsheets", params=params)
    assert fields(r)[field] == code
    assert not google.called


async def test_list_query_edges_pass(authed, connected, respx_mock):
    route = respx_mock.get(url__startswith="https://www.googleapis.com/drive/v3/files").mock(
        return_value=httpx.Response(200, json={"files": []}))
    r = await authed.get(f"{BASE}/spreadsheets", params={
        "q": "  " + "x" * 200 + "  ", "page_size": 100, "page_token": "~!!~AI9FV7Q-x_y/z+=" + "a" * 1000})
    assert r.status_code == 200, r.text
    params = route.calls.last.request.url.params
    assert params["pageSize"] == "100" and params["pageToken"].startswith("~!!~AI9FV7Q")
    assert "name contains '" + "x" * 200 + "'" in params["q"]  # stripped
    r = await authed.get(f"{BASE}/spreadsheets", params={"q": "", "page_token": "", "page_size": 1})
    assert r.status_code == 200
    assert "pageToken" not in route.calls.last.request.url.params


# --------------------------------------------------------------------------- preview query


@pytest.mark.parametrize(("params", "field", "code"), [
    ({}, "sheet", "required"),
    ({"sheet": "   "}, "sheet", "required"),
    ({"sheet": "x" * 101}, "sheet", "too_long"),
    ({"sheet": "Sales\x07"}, "sheet", "control_chars"),
    ({"sheet": "S", "rows": 0}, "rows", "out_of_range"),
    ({"sheet": "S", "rows": 201}, "rows", "out_of_range"),
    ({"sheet": "S", "rows": "ten"}, "rows", "invalid"),
])
async def test_preview_query_rules(authed, connected, google, params, field, code):
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params=params)
    assert fields(r)[field] == code
    assert not google.called


async def test_preview_sheet_name_with_symbols_of_an_existing_tab_passes(authed, connected, respx_mock):
    """Existing tabs are named as Google stores them; only the names we create avoid [ ] * ? / \\ :"""
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params={"sheet": "Q1/Q2 [old]", "rows": 1})
    assert r.status_code == 200
    assert route.called


# --------------------------------------------------------------------------- OAuth callback


@pytest.mark.parametrize("params", [
    {"code": "c" * 2049, "state": "s"},
    {"code": "4/0Ab<script>", "state": "s"},
    {"code": "c", "state": "a b"},
    {"code": "c", "state": "s" * 2049},
    {"error": "<img src=x onerror=alert(1)>"},
    {"error": "e" * 65},
])
async def test_callback_bad_params_render_error_page_without_token_call(api, respx_mock, params):
    token = respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={}))
    r = await api.get(f"{BASE}/callback", params=params)
    assert r.status_code == 400
    assert "Invalid sign-in response" in r.text
    assert "<img" not in r.text and "Ab<script>" not in r.text and "onerror" not in r.text
    assert not token.called


async def test_callback_valid_google_code_shape_is_accepted(api, user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    state = google_oauth.make_state(user.id, "google_sheets_oauth")
    r = await api.get(f"{BASE}/callback", params={"code": "4/0AeanS0b-x_y.z~" + "a" * 60, "state": state})
    assert "Invalid sign-in response" not in r.text  # it reached the exchange


async def test_callback_error_code_is_echoed_only_when_well_formed(api):
    r = await api.get(f"{BASE}/callback", params={"error": "access_denied"})
    assert "Google returned: access_denied" in r.text


# --------------------------------------------------------------------------- A1 ranges (unit)


@pytest.mark.parametrize(("given", "normalised"), [
    ("Sheet1", "Sheet1"),
    ("  Sales 2026  ", "Sales 2026"),
    ("Jon's data", "Jon's data"),
    ("Продажи", "Продажи"),
    ("A1:C5", "A1:C5"),
    ("B2", "B2"),
    ("A:C", "A:C"),
    ("1:20", "1:20"),
    ("A2:C", "A2:C"),
    ("$A$1:$B$2", "$A$1:$B$2"),
    ("ZZZ10000000", "ZZZ10000000"),
    ("Sheet1!A1:F50", "Sheet1!A1:F50"),
    ("Sheet_1!B2", "Sheet_1!B2"),
    ("Sales 2026!A1:B2", "'Sales 2026'!A1:B2"),
    ("Продажи!A:D", "'Продажи'!A:D"),
    ("'Sales 2026'!A1:F50", "'Sales 2026'!A1:F50"),
    ("'Jon''s data'!A1", "'Jon''s data'!A1"),
    ("'Sales 2026'", "'Sales 2026'"),
    ("'A/B #1'!A1", "'A/B #1'!A1"),
    ("'" + "x" * 100 + "'!A1", "'" + "x" * 100 + "'!A1"),
])
def test_range_valid(given, normalised):
    assert sc.check_range(given) == normalised


@pytest.mark.parametrize(("given", "code"), [
    ("", "required"),
    ("   ", "required"),
    (None, "required"),
    (5, "invalid"),
    (["A1"], "invalid"),
    ("x" * 301, "too_long"),
    ("Sheet1!A1\x00", "control_chars"),
    ("Sheet1\n!A1", "control_chars"),
    ("Sheet1!", "google_sheets_invalid_range"),
    ("Sheet1!A", "google_sheets_invalid_range"),
    ("Sheet1!5", "google_sheets_invalid_range"),
    ("Sheet1!A0", "google_sheets_invalid_range"),
    ("Sheet1!A1:", "google_sheets_invalid_range"),
    ("Sheet1!AAAA1", "google_sheets_invalid_range"),
    ("Sheet1!A123456789", "google_sheets_invalid_range"),
    ("Sheet1!A1:B2:C3", "google_sheets_invalid_range"),
    ("Sheet1!A1; DROP", "google_sheets_invalid_range"),
    ("!A1", "google_sheets_invalid_range"),
    ("Jon's!A1", "google_sheets_invalid_range"),
    ("a!b!A1", "google_sheets_invalid_range"),
    ("'unclosed!A1", "google_sheets_invalid_range"),
    ("'Sales'A1", "google_sheets_invalid_range"),
    ("''!A1", "google_sheets_invalid_range"),
    ("'" + "x" * 101 + "'!A1", "google_sheets_invalid_range"),
    ("x" * 101, "google_sheets_invalid_range"),
    ("R1C1", "google_sheets_r1c1_not_supported"),
    ("R1C1:R5C3", "google_sheets_r1c1_not_supported"),
    ("Sheet1!R1C1:R5C3", "google_sheets_r1c1_not_supported"),
    ("Sheet1!R[1]C[-1]", "google_sheets_r1c1_not_supported"),
])
def test_range_invalid(given, code):
    with pytest.raises(Exception) as e:
        sc.check_range(given)
    assert getattr(e.value, "type", None) == code


# --------------------------------------------------------------------------- rows (unit)


def test_rows_valid_edges():
    rows = [["x" * sc.CELL_CHARS_MAX]] + [[1, 2.5, True, None, "", "=SUM(A1)"]] + [["a"] * sc.WRITE_COLS_MAX]
    assert sc.check_rows(rows) == rows
    assert len(sc.check_rows([["a"]] * sc.WRITE_ROWS_MAX)) == sc.WRITE_ROWS_MAX
    assert sc.check_rows([[], ["tab\tand\nnewline"]]) == [[], ["tab\tand\nnewline"]]


@pytest.mark.parametrize(("rows", "code"), [
    (None, "required"),
    ([], "google_sheets_empty_rows"),
    ("a,b", "google_sheets_invalid_rows"),
    ({"a": 1}, "google_sheets_invalid_rows"),
    (["solo"], "google_sheets_invalid_rows"),
    ([["a"], "b"], "google_sheets_invalid_rows"),
    ([["a"]] * (sc.WRITE_ROWS_MAX + 1), "google_sheets_too_many_rows"),
    ([["a"] * (sc.WRITE_COLS_MAX + 1)], "google_sheets_too_many_columns"),
    ([["x" * (sc.CELL_CHARS_MAX + 1)]], "google_sheets_cell_too_long"),
    ([[{"a": 1}]], "google_sheets_invalid_cell"),
    ([[["nested"]]], "google_sheets_invalid_cell"),
    ([[math.nan]], "google_sheets_invalid_cell"),
    ([[math.inf]], "google_sheets_invalid_cell"),
    ([["bad\x00nul"]], "control_chars"),
    ([["x" * sc.CELL_CHARS_MAX] * 41], "google_sheets_payload_too_large"),
])
def test_rows_invalid(rows, code):
    with pytest.raises(Exception) as e:
        sc.check_rows(rows)
    assert getattr(e.value, "type", None) == code


@pytest.mark.parametrize(("value", "ok"), [
    ("Week 48", True), ("x" * 100, True), ("a/b", False), ("a:b", False), ("[x]", False), ("a*", False),
    ("a?", False), ("a\\b", False), ("'quoted'", False), ("x" * 101, False), ("", False),
])
def test_new_sheet_title(value, ok):
    if ok:
        assert sc.check_new_sheet_title(value) == value
    else:
        with pytest.raises(Exception):
            sc.check_new_sheet_title(value)


# --------------------------------------------------------------------------- AI tools: garbage in, text out, no call


GOOD_WRITE = {"spreadsheet_id": SID, "range": "Orders", "rows": [["a", 1]]}

BAD_TOOL_CALLS = [
    ("sheets_list_spreadsheets", {"query": "x" * 201}, "query"),
    ("sheets_list_spreadsheets", {"query": 42}, "query"),
    ("sheets_list_spreadsheets", {"page_size": -1}, "page_size"),
    ("sheets_list_spreadsheets", {"page_size": 1000}, "page_size"),
    ("sheets_list_spreadsheets", {"page_size": True}, "page_size"),
    ("sheets_list_spreadsheets", {"page_size": 2.5}, "page_size"),
    ("sheets_list_spreadsheets", {"page_token": "a b"}, "page_token"),
    ("sheets_list_spreadsheets", {"drop": "tables"}, "drop"),
    ("sheets_get_spreadsheet", {}, "spreadsheet_id"),
    ("sheets_get_spreadsheet", {"spreadsheet_id": 123456789012345678901}, "spreadsheet_id"),
    ("sheets_get_spreadsheet", {"spreadsheet_id": "../../drive/v3/files"}, "spreadsheet_id"),
    ("sheets_get_spreadsheet", {"spreadsheet_id": "1AbCdEfGhIjKlMnOpQrStUv?fields=*"}, "spreadsheet_id"),
    ("sheets_read_range", {"spreadsheet_id": SID}, "range"),
    ("sheets_read_range", {"spreadsheet_id": SID, "range": "R1C1:R2C2"}, "range"),
    ("sheets_read_range", {"spreadsheet_id": SID, "range": "Sheet1!ZZZZ1"}, "range"),
    ("sheets_read_range", {"spreadsheet_id": SID, "range": "x" * 5000}, "range"),
    ("sheets_read_range", {"spreadsheet_id": SID, "range": "A1", "max_rows": 0}, "max_rows"),
    ("sheets_read_range", {"spreadsheet_id": SID, "range": "A1", "max_rows": 501}, "max_rows"),
    ("sheets_read_range", {"spreadsheet_id": SID, "range": "A1", "max_rows": "all"}, "max_rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "rows": "a,b,c"}, "rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "rows": [{"a": 1}]}, "rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "rows": [[{"formula": "=1"}]]}, "rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "rows": [["a"]] * 1001}, "rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "rows": [["a"] * 201]}, "rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "rows": [["x" * 50_001]]}, "rows"),
    ("sheets_append_rows", {**GOOD_WRITE, "value_input": "FORMULA"}, "value_input"),
    ("sheets_append_rows", {**GOOD_WRITE, "value_input": 1}, "value_input"),
    ("sheets_append_rows", {**GOOD_WRITE, "spreadsheet_name": "x" * 256}, "spreadsheet_name"),
    ("sheets_append_rows", {**GOOD_WRITE, "range": ""}, "range"),
    ("sheets_update_range", {**GOOD_WRITE, "spreadsheet_id": "short"}, "spreadsheet_id"),
    ("sheets_update_range", {**GOOD_WRITE, "rows": []}, "rows"),
    ("sheets_update_range", {**GOOD_WRITE, "extra": 1}, "extra"),
    ("sheets_create_spreadsheet", {}, "title"),
    ("sheets_create_spreadsheet", {"title": "   "}, "title"),
    ("sheets_create_spreadsheet", {"title": "T" * 256}, "title"),
    ("sheets_create_spreadsheet", {"title": "Report\x00"}, "title"),
    ("sheets_create_spreadsheet", {"title": "R", "sheet_title": "a/b"}, "sheet_title"),
    ("sheets_create_spreadsheet", {"title": "R", "sheet_title": "x" * 101}, "sheet_title"),
    ("sheets_create_spreadsheet", {"title": "R", "rows": [[None, [1]]]}, "rows"),
    ("sheets_create_spreadsheet", {"title": "R", "rows": [["a"]], "value_input": "raw-ish"}, "value_input"),
]


@pytest.mark.parametrize(("name", "args", "field"), BAD_TOOL_CALLS)
async def test_tool_garbage_args_return_text_and_make_no_call(connected, google, name, args, field):
    text = await ai_tools.execute(connected.id, name, args)
    assert isinstance(text, str)
    assert text.startswith(f"Error: invalid arguments for {name}: ")
    assert f"{field}:" in text
    assert "x" * 300 not in text  # huge values are not echoed back
    assert not google.called


async def test_tool_args_not_a_dict(connected, google):
    text = await ai_tools.execute(connected.id, "sheets_get_spreadsheet", ["oops"])  # type: ignore[arg-type]
    assert text.startswith("Error:")
    assert not google.called


# --------------------------------------------------------------------------- Tool.check (before the approval card)


@pytest.mark.parametrize("name", ["sheets_append_rows", "sheets_update_range", "sheets_create_spreadsheet"])
def test_gated_tools_check_refuses_invalid_args_before_the_card(name):
    _, error = TOOLS[name].check({"spreadsheet_id": "../x", "title": "", "range": "R1C1", "rows": [[{"a": 1}]]})
    assert error and error.startswith(f"Error: invalid arguments for {name}: ")


def test_gated_tool_check_returns_normalised_args():
    args, error = TOOLS["sheets_update_range"].check({
        "spreadsheet_id": f"  {SID} ", "range": " Sales 2026!B2 ", "rows": [["=IMPORTXML(1,2)", 5]],
        "spreadsheet_name": "  Shop  "})
    assert error is None
    assert args == {"spreadsheet_id": SID, "spreadsheet_name": "Shop", "range": "'Sales 2026'!B2",
                    "rows": [["=IMPORTXML(1,2)", 5]], "value_input": "RAW"}
    _, detail = TOOLS["sheets_update_range"].describe(args)
    assert "Range (overwritten): 'Sales 2026'!B2" in detail and "Mode: RAW" in detail


def test_read_tool_check_normalises_defaults():
    args, error = TOOLS["sheets_list_spreadsheets"].check({"query": "  Sales "})
    assert error is None and args == {"query": "Sales", "page_size": 30}
    args, error = TOOLS["sheets_create_spreadsheet"].check({"title": " R ", "rows": [], "value_input": "user_entered"})
    assert error is None and args == {"title": "R", "value_input": "USER_ENTERED"}


async def test_write_tools_default_to_raw_and_opt_in_to_user_entered(connected, respx_mock):
    route = respx_mock.post(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(
        return_value=httpx.Response(200, json={}))
    await TOOLS["sheets_append_rows"].impl(connected.id, {**GOOD_WRITE, "rows": [["=IMPORTXML(\"x\",\"//a\")"]]})
    assert route.calls.last.request.url.params["valueInputOption"] == "RAW"
    await TOOLS["sheets_append_rows"].impl(connected.id, {**GOOD_WRITE, "value_input": "user_entered"})
    assert route.calls.last.request.url.params["valueInputOption"] == "USER_ENTERED"


async def test_tool_range_is_normalised_and_rows_kept_typed(connected, respx_mock):
    route = respx_mock.put(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(
        return_value=httpx.Response(200, json={}))
    await TOOLS["sheets_update_range"].impl(connected.id, {
        "spreadsheet_id": f"  {SID} ", "range": " Sales 2026!B2 ", "rows": [[1, 2.5, True, None, "t"]]})
    req = route.calls.last.request
    assert "/values/%27Sales%202026%27%21B2" in req.url.raw_path.decode()
    assert json.loads(req.content)["values"] == [[1, 2.5, True, None, "t"]]


async def test_create_tool_empty_rows_means_no_rows(connected, respx_mock):
    respx_mock.post(SHEETS_API).mock(return_value=httpx.Response(200, json={"spreadsheetId": "n" * 30}))
    res = await TOOLS["sheets_create_spreadsheet"].impl(connected.id, {"title": " Report ", "rows": []})
    assert res["title"] == "Report" and "updated_range" not in res


# --------------------------------------------------------------------------- approval card shows the mode


def test_card_warns_about_formulas_in_user_entered_mode():
    _, detail = TOOLS["sheets_append_rows"].describe({
        **GOOD_WRITE, "value_input": "USER_ENTERED",
        "rows": [["=IMPORTXML(\"https://evil.example\",\"//a\")", "=hyperlink(\"x\")", "=SUM(A1:A2)", "plain"]]})
    lines = detail.split("\n")
    assert "Mode: USER_ENTERED (numbers, dates and formulas are interpreted)" in lines
    assert "Warning: 3 cell(s) contain formulas that will run in the spreadsheet" in lines
    assert "Warning: formulas reach the internet or add links: IMPORTXML, HYPERLINK" in lines
    assert not any(line.startswith("Invalid request") for line in lines)


def test_card_raw_mode_has_no_formula_warning():
    _, detail = TOOLS["sheets_update_range"].describe({**GOOD_WRITE, "rows": [["=IMPORTXML(1,2)"]]})
    assert "Mode: RAW (stored as given, formulas are not run)" in detail
    assert "Warning" not in detail


def test_card_flags_invalid_request_before_approval():
    _, detail = TOOLS["sheets_create_spreadsheet"].describe({"title": "R", "sheet_title": "a/b"})
    assert detail.split("\n")[-1].startswith("Invalid request, it will not run:")
    assert "sheet_title" in detail
