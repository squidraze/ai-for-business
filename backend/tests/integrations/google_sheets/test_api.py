"""Sheets / Drive API calls: listing, reading, writing, error mapping and retries."""

import json
from urllib.parse import unquote

import httpx
import pytest

from app.integrations.google_sheets import client as gs
from tests.conftest import error_code

from .conftest import DRIVE_FILES, SHEETS_API, SID

BASE = "/api/v1/connectors/google_sheets"


def drive(respx_mock):
    return respx_mock.get(url__startswith=DRIVE_FILES)


def values_path(request: httpx.Request) -> str:
    """The decoded A1 range of a values URL."""
    raw = request.url.raw_path.decode().split("?")[0]
    return unquote(raw.split("/values/", 1)[1])


def google_error(status: int, message: str, *, reason: str | None = None, gstatus: str | None = None):
    err = {"code": status, "message": message}
    if reason:
        err["errors"] = [{"reason": reason, "message": message}]
    if gstatus:
        err["status"] = gstatus
    return httpx.Response(status, json={"error": err})


# --------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("path", [
    "/spreadsheets", f"/spreadsheets/{SID}", f"/spreadsheets/{SID}/preview?sheet=Sheet1", "/me",
])
async def test_every_endpoint_not_connected_is_409(authed, path):
    r = await authed.get(BASE + path)
    assert r.status_code == 409
    assert error_code(r) == "google_sheets_not_connected"
    assert r.json()["detail"]["message"]


@pytest.mark.parametrize("call", [
    lambda u: gs.append_rows(u, "s", "Sheet1", [["a"]]),
    lambda u: gs.update_range(u, "s", "Sheet1!A1", [["a"]]),
    lambda u: gs.create_spreadsheet(u, "T"),
    lambda u: gs.read_range(u, "s", "Sheet1"),
])
async def test_client_writes_not_connected(user, call):
    with pytest.raises(gs.NotConnected):
        await call(user.id)


# --------------------------------------------------------------------------- list


async def test_list_spreadsheets_shape_and_query(authed, connected, respx_mock):
    route = drive(respx_mock).mock(return_value=httpx.Response(200, json={
        "nextPageToken": "page-2",
        "files": [
            {"id": "s1", "name": "Sales", "modifiedTime": "2026-11-29T10:00:00Z",
             "webViewLink": "https://docs.google.com/spreadsheets/d/s1/edit",
             "owners": [{"displayName": "Ali", "emailAddress": "ali@gmail.com"}]},
            {"id": "s2", "name": None, "owners": [{"emailAddress": "x@gmail.com"}]},
            {"id": "s3"},
        ],
    }))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 200
    body = r.json()
    assert body["next_page_token"] == "page-2"
    first = body["items"][0]
    assert set(first) >= {"id", "name", "modified_time", "url", "owner"}
    assert first == {"id": "s1", "name": "Sales", "modified_time": "2026-11-29T10:00:00Z",
                     "url": "https://docs.google.com/spreadsheets/d/s1/edit", "owner": "Ali"}
    assert body["items"][1]["name"] == "" and body["items"][1]["owner"] == "x@gmail.com"
    assert body["items"][2]["url"] == "https://docs.google.com/spreadsheets/d/s3/edit"
    assert body["items"][2]["owner"] is None

    params = route.calls.last.request.url.params
    assert params["q"] == "mimeType = 'application/vnd.google-apps.spreadsheet' and trashed = false"
    assert params["orderBy"] == "modifiedTime desc"
    assert params["pageSize"] == "30"
    assert params["supportsAllDrives"] == "true" and params["includeItemsFromAllDrives"] == "true"
    assert "nextPageToken" in params["fields"]
    assert "pageToken" not in params
    assert route.calls.last.request.headers["Authorization"] == "Bearer at-1"


async def test_list_search_escapes_quotes_and_backslashes(authed, connected, respx_mock):
    route = drive(respx_mock).mock(return_value=httpx.Response(200, json={"files": []}))
    r = await authed.get(f"{BASE}/spreadsheets", params={"q": "  Ali's \\ report ", "page_token": "tok-2",
                                                         "page_size": 5})
    assert r.status_code == 200
    params = route.calls.last.request.url.params
    assert params["q"].endswith(" and name contains 'Ali\\'s \\\\ report'")
    assert params["pageToken"] == "tok-2"
    assert params["pageSize"] == "5"


async def test_list_empty_is_200_with_empty_items(authed, connected, respx_mock):
    drive(respx_mock).mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 200
    assert r.json() == {"items": [], "next_page_token": None}


@pytest.mark.parametrize("size", [0, 101])
async def test_list_page_size_bounds(authed, connected, size):
    r = await authed.get(f"{BASE}/spreadsheets", params={"page_size": size})
    assert r.status_code == 422


async def test_list_client_clamps_page_size(connected, respx_mock):
    route = drive(respx_mock).mock(return_value=httpx.Response(200, json={"files": []}))
    await gs.list_spreadsheets(connected.id, page_size=500)
    assert route.calls.last.request.url.params["pageSize"] == "100"
    await gs.list_spreadsheets(connected.id, q="   ")
    assert "name contains" not in route.calls.last.request.url.params["q"]


# --------------------------------------------------------------------------- get spreadsheet


async def test_get_spreadsheet_shape(authed, connected, respx_mock):
    route = respx_mock.get(f"{SHEETS_API}/{SID}").mock(return_value=httpx.Response(200, json={
        "spreadsheetId": SID,
        "spreadsheetUrl": "https://docs.google.com/spreadsheets/d/x/edit",
        "properties": {"title": "Shop", "timeZone": "Asia/Tashkent"},
        "sheets": [
            {"properties": {"sheetId": 0, "title": "Sales 2026", "index": 0, "sheetType": "GRID",
                            "gridProperties": {"rowCount": 1000, "columnCount": 26}}},
            {"properties": {"sheetId": 7, "title": "Chart", "index": 1, "sheetType": "OBJECT"}},
        ],
    }))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == SID and body["title"] == "Shop" and body["time_zone"] == "Asia/Tashkent"
    assert body["url"] == "https://docs.google.com/spreadsheets/d/x/edit"
    assert body["sheets"][0] == {"id": 0, "title": "Sales 2026", "index": 0, "type": "GRID",
                                 "row_count": 1000, "column_count": 26}
    assert body["sheets"][1]["row_count"] is None
    assert "sheets(properties" in route.calls.last.request.url.params["fields"]


async def test_get_spreadsheet_minimal_response(connected, respx_mock):
    respx_mock.get(f"{SHEETS_API}/abc").mock(return_value=httpx.Response(200, json={}))
    res = await gs.get_spreadsheet(connected.id, "abc")
    assert res == {"id": "abc", "title": "", "url": "https://docs.google.com/spreadsheets/d/abc/edit",
                   "time_zone": None, "sheets": []}


async def test_get_spreadsheet_not_found(authed, connected, respx_mock):
    respx_mock.get(f"{SHEETS_API}/{SID}").mock(return_value=google_error(404, "Requested entity was not found.",
                                                                        gstatus="NOT_FOUND"))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}")
    assert r.status_code == 404
    assert error_code(r) == "google_sheets_not_found"


# --------------------------------------------------------------------------- read range / preview


async def test_read_range_trims_cells_rows_cols(connected, respx_mock):
    long = "x" * 300
    values = [[long] + [f"c{i}" for i in range(59)]] + [[str(i)] for i in range(599)]
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=httpx.Response(200, json={"range": "Sheet1!A1:BH600", "values": values}))

    res = await gs.read_range(connected.id, "sid", "Sheet1!A1:BH600", max_rows=10_000)

    assert len(res["items"]) == gs.MAX_READ_ROWS == 500
    assert len(res["items"][0]) == gs.MAX_READ_COLS == 50
    assert len(res["items"][0][0]) == gs.MAX_CELL_CHARS == 200 and res["items"][0][0].endswith("…")
    assert res["row_count"] == 600
    assert res["column_count"] == 50
    assert res["truncated"] is True
    assert res["range"] == "Sheet1!A1:BH600"
    params = route.calls.last.request.url.params
    assert params["majorDimension"] == "ROWS" and params["valueRenderOption"] == "FORMATTED_VALUE"


async def test_read_range_cell_of_exactly_200_chars_untouched(connected, respx_mock):
    respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=httpx.Response(200, json={"values": [["y" * 200, None]]}))
    res = await gs.read_range(connected.id, "sid", "A1:B1")
    assert res["items"] == [["y" * 200, ""]]
    assert res["truncated"] is False
    assert res["range"] == "A1:B1"


async def test_read_range_only_wide_rows_flag_truncated(connected, respx_mock):
    respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=httpx.Response(200, json={"values": [["v"] * 51]}))
    res = await gs.read_range(connected.id, "sid", "Sheet1")
    assert res["truncated"] is True and res["row_count"] == 1


async def test_read_range_max_rows_and_empty(connected, respx_mock):
    respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(side_effect=[
        httpx.Response(200, json={"values": [["1"], ["2"], ["3"]]}),
        httpx.Response(200, json={"range": "Sheet1!A1:Z1000"}),
    ])
    res = await gs.read_range(connected.id, "sid", "Sheet1", max_rows=2)
    assert res["items"] == [["1"], ["2"]] and res["truncated"] is True
    empty = await gs.read_range(connected.id, "sid", "Sheet1")
    assert empty == {"range": "Sheet1!A1:Z1000", "items": [], "row_count": 0, "column_count": 0, "truncated": False}


async def test_read_range_requires_range(connected):
    with pytest.raises(gs.IntegrationError) as e:
        await gs.read_range(connected.id, "sid", "  ")
    assert e.value.code == "google_sheets_invalid_range"


@pytest.mark.parametrize(("given", "sent"), [
    ("Sales 2026", "'Sales 2026'"),
    ("Sheet1", "'Sheet1'"),
    ("Jon's data", "'Jon''s data'"),
    ("Продажи", "'Продажи'"),
    ("  Orders  ", "'Orders'"),
    ("'Sales 2026'!A1:F50", "'Sales 2026'!A1:F50"),
    ("'Sales 2026'", "'Sales 2026'"),
    ("Sheet1!A:D", "Sheet1!A:D"),
    ("A1:C5", "A1:C5"),
    ("$A$1:$B$2", "$A$1:$B$2"),
    ("A:C", "A:C"),
    ("1:20", "1:20"),
    ("B2", "B2"),
])
async def test_bare_tab_names_are_quoted(connected, respx_mock, given, sent):
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=httpx.Response(200, json={"values": [["a"]]}))
    await gs.read_range(connected.id, "sid", given)
    assert values_path(route.calls.last.request) == sent


def test_sheet_ref_doubles_apostrophes():
    assert gs.sheet_ref("It's Bob's") == "'It''s Bob''s'"


async def test_range_with_slash_and_hash_is_url_encoded(connected, respx_mock):
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=httpx.Response(200, json={}))
    await gs.read_range(connected.id, "sid", "'A/B #1'!A1")
    raw = route.calls.last.request.url.raw_path.decode()
    assert "/values/%27A%2FB%20%231%27%21A1" in raw


async def test_preview_endpoint(authed, connected, respx_mock):
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(
        return_value=httpx.Response(200, json={"range": "'Sales 2026'!A1:C3", "values": [["a", "b"], ["c"]]}))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params={"sheet": "Sales 2026", "rows": 3})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"range", "items", "row_count", "column_count", "truncated"}
    assert body["items"] == [["a", "b"], ["c"]] and body["column_count"] == 2 and body["truncated"] is False
    assert values_path(route.calls.last.request) == "'Sales 2026'!1:3"


async def test_preview_default_rows_and_apostrophe(authed, connected, respx_mock):
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(
        return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params={"sheet": "Jon's"})
    assert r.status_code == 200 and r.json()["items"] == []
    assert values_path(route.calls.last.request) == "'Jon''s'!1:50"


@pytest.mark.parametrize("params", [
    {"sheet": "S", "rows": 0}, {"sheet": "S", "rows": 201}, {"sheet": ""}, {}, {"sheet": "S", "rows": "x"},
])
async def test_preview_param_bounds(authed, connected, params):
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params=params)
    assert r.status_code == 422


async def test_preview_rows_200_allowed(authed, connected, respx_mock):
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(
        return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params={"sheet": "S", "rows": 200})
    assert r.status_code == 200
    assert values_path(route.calls.last.request) == "'S'!1:200"


async def test_preview_client_clamps_rows(connected, respx_mock):
    route = respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=httpx.Response(200, json={}))
    await gs.preview(connected.id, "sid", "S", rows=5000)
    assert values_path(route.calls.last.request) == "'S'!1:200"


# --------------------------------------------------------------------------- writes


async def test_append_rows_payload(connected, respx_mock):
    route = respx_mock.post(url__startswith=f"{SHEETS_API}/sid/values/").mock(return_value=httpx.Response(200, json={
        "updates": {"updatedRange": "'Orders'!A5:C6", "updatedRows": 2, "updatedCells": 6}}))
    res = await gs.append_rows(connected.id, "sid", "Orders", [["2026-11-30", "Ali", 150000], ["x", None, True]])
    req = route.calls.last.request
    assert req.url.raw_path.decode().split("?")[0].endswith("/values/%27Orders%27:append")
    assert req.url.params["valueInputOption"] == "RAW"
    assert req.url.params["insertDataOption"] == "INSERT_ROWS"
    assert json.loads(req.content) == {"majorDimension": "ROWS",
                                       "values": [["2026-11-30", "Ali", 150000], ["x", None, True]]}
    assert res == {"status": "ok", "spreadsheet_id": "sid", "updated_range": "'Orders'!A5:C6", "updated_rows": 2,
                   "updated_cells": 6, "url": "https://docs.google.com/spreadsheets/d/sid/edit"}


async def test_append_raw_and_scalar_rows_coerced(connected, respx_mock):
    route = respx_mock.post(url__startswith=f"{SHEETS_API}/sid/values/").mock(return_value=httpx.Response(200, json={}))
    res = await gs.append_rows(connected.id, "sid", "Sheet1!A1", ["solo", {"a": 1}], value_input="user_entered")
    req = route.calls.last.request
    assert req.url.params["valueInputOption"] == "USER_ENTERED"
    assert json.loads(req.content)["values"] == [["solo"], ["{'a': 1}"]]
    assert res["updated_rows"] is None


@pytest.mark.parametrize("rows", [[], None, "abc", {"a": 1}])
async def test_append_empty_rows_rejected_without_calling_google(connected, rows):
    with pytest.raises(gs.IntegrationError) as e:
        await gs.append_rows(connected.id, "sid", "Sheet1", rows)
    assert e.value.code == "google_sheets_empty_rows" and e.value.status_code == 400


async def test_write_too_many_rows(connected):
    with pytest.raises(gs.IntegrationError) as e:
        await gs.update_range(connected.id, "sid", "A1", [["x"]] * (gs.MAX_WRITE_ROWS + 1))
    assert e.value.code == "google_sheets_invalid_request"


async def test_append_and_update_require_range(connected):
    for fn in (gs.append_rows, gs.update_range):
        with pytest.raises(gs.IntegrationError) as e:
            await fn(connected.id, "sid", "", [["x"]])
        assert e.value.code == "google_sheets_invalid_range"


async def test_update_range_payload(connected, respx_mock):
    route = respx_mock.put(url__startswith=f"{SHEETS_API}/sid/values/").mock(return_value=httpx.Response(200, json={
        "updatedRange": "Sheet1!B2:C2", "updatedRows": 1, "updatedCells": 2}))
    res = await gs.update_range(connected.id, "sid", "Sheet1!B2", [["1", "=SUM(A1:A3)"]], value_input="bogus")
    req = route.calls.last.request
    assert values_path(req) == "Sheet1!B2"
    assert req.url.params["valueInputOption"] == "RAW"
    assert "insertDataOption" not in req.url.params
    assert json.loads(req.content) == {"majorDimension": "ROWS", "values": [["1", "=SUM(A1:A3)"]]}
    assert res["updated_range"] == "Sheet1!B2:C2" and res["updated_cells"] == 2 and res["status"] == "ok"


async def test_create_spreadsheet_with_rows(connected, respx_mock):
    create = respx_mock.post(SHEETS_API).mock(return_value=httpx.Response(200, json={
        "spreadsheetId": "new1", "spreadsheetUrl": "https://docs.google.com/spreadsheets/d/new1/edit",
        "properties": {"title": "Report"}, "sheets": [{"properties": {"title": "Week 48"}}]}))
    write = respx_mock.put(url__startswith=f"{SHEETS_API}/new1/values/").mock(return_value=httpx.Response(200, json={
        "updatedRange": "'Week 48'!A1:B2", "updatedRows": 2}))
    res = await gs.create_spreadsheet(connected.id, "  Report ", " Week 48 ", [["a", "b"], ["1", "2"]], "RAW")
    assert json.loads(create.calls.last.request.content) == {
        "properties": {"title": "Report"}, "sheets": [{"properties": {"title": "Week 48"}}]}
    assert "spreadsheetId" in create.calls.last.request.url.params["fields"]
    wreq = write.calls.last.request
    assert values_path(wreq) == "'Week 48'!A1"
    assert wreq.url.params["valueInputOption"] == "RAW"
    assert json.loads(wreq.content)["values"] == [["a", "b"], ["1", "2"]]
    assert res == {"status": "ok", "id": "new1", "title": "Report",
                   "url": "https://docs.google.com/spreadsheets/d/new1/edit", "sheet": "Week 48",
                   "updated_range": "'Week 48'!A1:B2", "updated_rows": 2}


async def test_create_spreadsheet_defaults_without_rows(connected, respx_mock):
    create = respx_mock.post(SHEETS_API).mock(return_value=httpx.Response(200, json={"spreadsheetId": "n2"}))
    res = await gs.create_spreadsheet(connected.id, "", None)
    assert json.loads(create.calls.last.request.content) == {
        "properties": {"title": "Untitled spreadsheet"}, "sheets": [{"properties": {"title": "Sheet1"}}]}
    assert res == {"status": "ok", "id": "n2", "title": "Untitled spreadsheet",
                   "url": "https://docs.google.com/spreadsheets/d/n2/edit", "sheet": "Sheet1"}


async def test_create_spreadsheet_without_id_is_unavailable(connected, respx_mock):
    respx_mock.post(SHEETS_API).mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.create_spreadsheet(connected.id, "T")
    assert e.value.code == "google_sheets_unavailable" and e.value.status_code == 502


# --------------------------------------------------------------------------- error mapping


@pytest.mark.parametrize(("resp", "status", "code"), [
    (google_error(400, "Unable to parse range: Nope!A1", gstatus="INVALID_ARGUMENT"), 400, "invalid_range"),
    (google_error(400, "Invalid values[0][0]", gstatus="INVALID_ARGUMENT"), 400, "invalid_request"),
    (google_error(403, "The caller does not have permission", gstatus="PERMISSION_DENIED"), 403, "forbidden"),
    (google_error(403, "Request had insufficient authentication scopes.", gstatus="PERMISSION_DENIED"),
     403, "missing_scopes"),
    (google_error(403, "Insufficient Permission: Request had insufficient authentication scopes.",
                  reason="insufficientPermissions"), 403, "missing_scopes"),
    (google_error(404, "Requested entity was not found."), 404, "not_found"),
    (google_error(500, "Internal error"), 502, "unavailable"),
    (httpx.Response(503, text="<html>down</html>"), 502, "unavailable"),
])
async def test_error_mapping(authed, connected, respx_mock, resp, status, code):
    respx_mock.get(url__startswith=f"{SHEETS_API}/{SID}/values/").mock(return_value=resp)
    r = await authed.get(f"{BASE}/spreadsheets/{SID}/preview", params={"sheet": "S"})
    assert r.status_code == status
    assert error_code(r) == f"google_sheets_{code}"
    assert r.status_code != 401


async def test_invalid_range_message_keeps_google_text(connected, respx_mock):
    respx_mock.get(url__startswith=f"{SHEETS_API}/sid/values/").mock(
        return_value=google_error(400, "Unable to parse range: Nope!A1"))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.read_range(connected.id, "sid", "Nope!A1")
    assert "Nope!A1" in str(e.value)


async def test_timeout_is_unavailable(authed, connected, respx_mock):
    drive(respx_mock).mock(side_effect=httpx.ConnectTimeout("t"))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 503
    assert error_code(r) == "google_sheets_unavailable"


async def test_read_timeout_is_unavailable(connected, respx_mock):
    respx_mock.get(f"{SHEETS_API}/abc").mock(side_effect=httpx.ReadTimeout("t"))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.get_spreadsheet(connected.id, "abc")
    assert e.value.code == "google_sheets_unavailable"


async def test_malformed_json_body_is_unavailable(authed, connected, respx_mock):
    drive(respx_mock).mock(return_value=httpx.Response(200, text="<html>not json</html>"))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 502
    assert error_code(r) == "google_sheets_unavailable"


async def test_non_dict_success_body_is_unavailable(connected, respx_mock):
    drive(respx_mock).mock(return_value=httpx.Response(200, json=["not", "an", "object"]))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.list_spreadsheets(connected.id)
    assert e.value.code == "google_sheets_unavailable" and e.value.status_code == 502


async def test_non_dict_error_body(authed, connected, respx_mock):
    drive(respx_mock).mock(return_value=httpx.Response(400, json=["weird"]))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 400
    assert error_code(r) == "google_sheets_invalid_request"


async def test_string_error_body(connected, respx_mock):
    drive(respx_mock).mock(return_value=httpx.Response(403, json={"error": "access_denied"}))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.list_spreadsheets(connected.id)
    assert e.value.code == "google_sheets_forbidden"


async def test_empty_success_body(connected, respx_mock):
    respx_mock.put(url__startswith=f"{SHEETS_API}/sid/values/").mock(return_value=httpx.Response(200))
    res = await gs.update_range(connected.id, "sid", "A1", [["x"]])
    assert res["updated_range"] is None


# --------------------------------------------------------------------------- rate limits


async def test_429_retried_with_backoff_then_success(authed, connected, respx_mock, sleeps):
    route = drive(respx_mock).mock(side_effect=[
        google_error(429, "Quota exceeded", gstatus="RESOURCE_EXHAUSTED"),
        google_error(429, "Quota exceeded", gstatus="RESOURCE_EXHAUSTED"),
        httpx.Response(200, json={"files": [{"id": "s1", "name": "A"}]}),
    ])
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 200 and r.json()["items"][0]["id"] == "s1"
    assert route.call_count == 3
    assert sleeps == [1.5, 2.5]  # 2**attempt + jitter(0.5)


@pytest.mark.parametrize("reason", ["rateLimitExceeded", "userRateLimitExceeded"])
async def test_403_rate_limit_retried(connected, respx_mock, sleeps, reason):
    route = drive(respx_mock).mock(side_effect=[
        google_error(403, "Rate Limit Exceeded", reason=reason),
        httpx.Response(200, json={"files": []}),
    ])
    res = await gs.list_spreadsheets(connected.id)
    assert res["items"] == []
    assert route.call_count == 2 and len(sleeps) == 1


async def test_rate_limit_exhausted(authed, connected, respx_mock, sleeps):
    route = drive(respx_mock).mock(return_value=google_error(429, "Quota exceeded"))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 429
    assert error_code(r) == "google_sheets_rate_limited"
    assert route.call_count == gs.MAX_RETRIES + 1
    assert len(sleeps) == gs.MAX_RETRIES
    assert all(s <= 4 for s in sleeps)


async def test_backoff_is_capped(connected, respx_mock, monkeypatch, sleeps):
    monkeypatch.setattr(gs, "MAX_RETRIES", 5)
    monkeypatch.setattr(gs.random, "random", lambda: 0.99)
    drive(respx_mock).mock(return_value=google_error(429, "q"))
    with pytest.raises(gs.IntegrationError):
        await gs.list_spreadsheets(connected.id)
    assert sleeps[-1] == 4 and max(sleeps) == 4


async def test_plain_403_is_not_retried(connected, respx_mock, sleeps):
    route = drive(respx_mock).mock(return_value=google_error(403, "nope", reason="forbidden"))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.list_spreadsheets(connected.id)
    assert e.value.code == "google_sheets_forbidden"
    assert route.call_count == 1 and sleeps == []
