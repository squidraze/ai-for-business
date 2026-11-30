"""AI tools, approval summaries and the integration object contract."""

import json

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations import INTEGRATIONS
from app.integrations.google_sheets import client as gs
from app.integrations.google_sheets import integration
from app.integrations.google_sheets import tools as st

from .conftest import DRIVE_FILES, SHEETS_API, SID

TOOLS = {t.name: t for t in integration.tools}
GATED = {"sheets_append_rows", "sheets_update_range", "sheets_create_spreadsheet"}
READ = {"sheets_list_spreadsheets", "sheets_get_spreadsheet", "sheets_read_range"}


# --------------------------------------------------------------------------- contract


def test_integration_contract():
    assert integration.id == "google_sheets"
    assert integration.title == "Google Sheets"
    for text in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint,
                 integration.prompt_approval):
        assert text.strip()
    assert integration in INTEGRATIONS
    paths = {r.path for r in integration.router.routes}
    assert paths and all(p.startswith("/api/v1/connectors/google_sheets/") for p in paths)
    assert set(TOOLS) == GATED | READ
    assert all(t.connector == "google_sheets" for t in integration.tools)


async def test_status_and_summary(user, connected):
    from tests.conftest import make_user
    other = make_user()
    assert await integration.status(connected.id) is True
    assert integration.account_summary(connected.id) == {"email": "owner@gmail.com"}
    assert await integration.is_connected(other.id) is False
    assert integration.account_summary(other.id) is None


def test_gated_tools_have_summaries_and_reads_do_not():
    for name in GATED:
        assert TOOLS[name].gated is True and TOOLS[name].summarize is not None
    for name in READ:
        assert TOOLS[name].gated is False


def test_schemas_require_ids():
    req = {n: t.schema["function"]["parameters"]["required"] for n, t in TOOLS.items()}
    assert req["sheets_read_range"] == ["spreadsheet_id", "range"]
    assert req["sheets_append_rows"] == ["spreadsheet_id", "range", "rows"]
    assert req["sheets_update_range"] == ["spreadsheet_id", "range", "rows"]
    assert req["sheets_create_spreadsheet"] == ["title"]


# --------------------------------------------------------------------------- approval summaries


def test_append_summary_truncates_rows_and_cells():
    rows = [[f"row{i}", "c" * 100] for i in range(25)]
    title, detail = TOOLS["sheets_append_rows"].describe(
        {"spreadsheet_id": SID, "spreadsheet_name": "Orders", "range": "Orders", "rows": rows})
    assert title == "Add rows to Google Sheets"
    lines = detail.split("\n")
    assert lines[0] == f"Spreadsheet: Orders ({SID})"
    assert lines[1] == "Range: Orders"
    assert lines[2] == "Mode: RAW (stored as given, formulas are not run)"
    assert lines[3] == "Rows to add (25):"
    shown = lines[4:-1]
    assert len(shown) == st.SUMMARY_ROWS == 10
    assert shown[0] == "row0 | " + "c" * 39 + "…"
    assert shown[-1].startswith("row9 |")
    assert lines[-1] == "… and 15 more rows"
    assert "row10" not in detail


def test_summary_line_cap_and_scalar_rows():
    _, detail = TOOLS["sheets_update_range"].describe(
        {"spreadsheet_id": "sid", "range": "A1", "rows": [["x" * 40] * 10, "solo"]})
    lines = detail.split("\n")
    assert lines[0] == "Spreadsheet: sid"
    assert lines[1] == "Range (overwritten): A1"
    assert lines[2].startswith("Mode: RAW")
    assert lines[3] == "New values (2 rows):"
    assert len(lines[4]) == st.SUMMARY_LINE and lines[4].endswith("…")
    assert lines[5] == "solo"
    # a short id and a scalar row are refused: the card says so before the user approves
    assert lines[6].startswith("Invalid request, it will not run:") and "spreadsheet_id" in lines[6]


def test_create_summary():
    title, detail = TOOLS["sheets_create_spreadsheet"].describe({"title": "T" * 200})
    assert title == "Create a Google Sheets spreadsheet"
    assert detail.split("\n") == ["Title: " + "T" * 119 + "…", "Tab: Sheet1"]
    _, detail = TOOLS["sheets_create_spreadsheet"].describe(
        {"title": "Report", "sheet_title": "Week", "rows": [["a", None]]})
    assert detail.split("\n") == ["Title: Report", "Tab: Week", "Mode: RAW (stored as given, formulas are not run)",
                                  "Rows (1):", "a | "]


@pytest.mark.parametrize("args", [
    {}, {"rows": "not a list"}, {"rows": None}, {"rows": [None, 5, {"a": 1}]}, {"spreadsheet_name": 123},
    {"title": None, "rows": "x"},
])
def test_describe_never_raises(args):
    for name in GATED:
        title, detail = TOOLS[name].describe(args)
        assert isinstance(title, str) and title and isinstance(detail, str)


def test_describe_with_non_dict_args_falls_back():
    for name in GATED:
        title, detail = TOOLS[name].describe(None)  # type: ignore[arg-type]
        assert title == name


def test_empty_rows_summary():
    _, detail = TOOLS["sheets_append_rows"].describe({"spreadsheet_id": SID, "range": "A", "rows": []})
    assert "(no rows)" in detail
    assert detail.endswith("rows: There are no rows to write")


# --------------------------------------------------------------------------- execution (as the runner does it)


async def test_tools_not_connected_text(user):
    for name, args in [
        ("sheets_list_spreadsheets", {}),
        ("sheets_get_spreadsheet", {"spreadsheet_id": SID}),
        ("sheets_read_range", {"spreadsheet_id": SID, "range": "A1"}),
        ("sheets_append_rows", {"spreadsheet_id": SID, "range": "A1", "rows": [["x"]]}),
    ]:
        text = await ai_tools.execute(user.id, name, args)
        assert "Google Sheets is not connected" in text and "Connectors" in text


async def test_list_tool_empty_and_search_text(connected, respx_mock):
    route = respx_mock.get(url__startswith=DRIVE_FILES).mock(return_value=httpx.Response(200, json={"files": []}))
    text = await ai_tools.execute(connected.id, "sheets_list_spreadsheets", {})
    assert text == "The user has no Google Sheets spreadsheets."
    text = await ai_tools.execute(connected.id, "sheets_list_spreadsheets", {"query": "Sales", "page_size": 5})
    assert text == "No spreadsheets named like 'Sales' were found."
    assert route.calls.last.request.url.params["pageSize"] == "5"


async def test_list_tool_returns_items(connected, respx_mock):
    route = respx_mock.get(url__startswith=DRIVE_FILES).mock(return_value=httpx.Response(200, json={
        "files": [{"id": "s1", "name": "Sales"}], "nextPageToken": "n"}))
    text = await ai_tools.execute(connected.id, "sheets_list_spreadsheets", {"page_token": "p"})
    data = json.loads(text)
    assert data["items"][0]["id"] == "s1" and data["next_page_token"] == "n"
    assert route.calls.last.request.url.params["pageToken"] == "p"


async def test_get_tool(connected, respx_mock):
    respx_mock.get(f"{SHEETS_API}/{SID}").mock(return_value=httpx.Response(200, json={
        "properties": {"title": "Shop"}, "sheets": [{"properties": {"title": "Sales 2026", "sheetId": 0}}]}))
    data = json.loads(await ai_tools.execute(connected.id, "sheets_get_spreadsheet", {"spreadsheet_id": SID}))
    assert data["title"] == "Shop" and data["sheets"][0]["title"] == "Sales 2026"


async def test_read_tool_empty_and_values(connected, respx_mock):
    respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(side_effect=[
        httpx.Response(200, json={"range": "Sheet1!A1:C3"}),
        httpx.Response(200, json={"range": "Sheet1!A1:B2", "values": [["a", "b"], ["c"]]}),
    ])
    text = await ai_tools.execute(connected.id, "sheets_read_range", {"spreadsheet_id": SID, "range": "Sheet1"})
    assert text == "The range Sheet1!A1:C3 is empty (no values)."
    data = json.loads(await ai_tools.execute(connected.id, "sheets_read_range",
                                             {"spreadsheet_id": SID, "range": "Sheet1", "max_rows": 1}))
    assert data["items"] == [["a", "b"]] and data["truncated"] is True


async def test_read_tool_missing_arg_and_bad_range(connected, respx_mock):
    text = await ai_tools.execute(connected.id, "sheets_read_range", {"spreadsheet_id": SID})
    assert text.startswith("Error:") and "range: missing required argument" in text
    respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(return_value=httpx.Response(
        400, json={"error": {"code": 400, "message": "Unable to parse range: Nope!A1"}}))
    text = await ai_tools.execute(connected.id, "sheets_read_range", {"spreadsheet_id": SID, "range": "Nope!A1"})
    assert text.startswith("Error:") and "could not understand that range" in text


async def test_append_tool_impl_sends_payload(connected, respx_mock):
    route = respx_mock.post(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(return_value=httpx.Response(
        200, json={"updates": {"updatedRows": 1}}))
    res = await TOOLS["sheets_append_rows"].impl(connected.id, {
        "spreadsheet_id": SID, "range": "Orders", "rows": [["a", "1"]], "value_input": "RAW"})
    assert res["updated_rows"] == 1
    req = route.calls.last.request
    assert req.url.params["valueInputOption"] == "RAW" and req.url.params["insertDataOption"] == "INSERT_ROWS"
    assert json.loads(req.content)["values"] == [["a", "1"]]


async def test_update_tool_impl_sends_payload(connected, respx_mock):
    route = respx_mock.put(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(return_value=httpx.Response(
        200, json={"updatedCells": 2}))
    res = await TOOLS["sheets_update_range"].impl(connected.id, {
        "spreadsheet_id": SID, "range": "Sheet1!B2", "rows": [["x", "y"]]})
    assert res["updated_cells"] == 2
    assert route.calls.last.request.url.params["valueInputOption"] == "RAW"  # default; USER_ENTERED is opt-in


async def test_create_tool_impl(connected, respx_mock):
    create = respx_mock.post(SHEETS_API).mock(return_value=httpx.Response(200, json={"spreadsheetId": "n1"}))
    res = await TOOLS["sheets_create_spreadsheet"].impl(connected.id, {"title": "Report", "rows": []})
    assert res["id"] == "n1" and res["url"].endswith("/d/n1/edit")
    assert json.loads(create.calls.last.request.content)["properties"]["title"] == "Report"


async def test_append_tool_empty_rows_text(connected):
    text = await ai_tools.execute(connected.id, "sheets_append_rows",
                                  {"spreadsheet_id": SID, "range": "A", "rows": []})
    assert "There are no rows to write" in text
