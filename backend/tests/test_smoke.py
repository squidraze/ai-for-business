from tests.conftest import error_code


async def test_health(api):
    r = await api.get("/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


async def test_connectors_summary_requires_auth(api):
    r = await api.get("/api/v1/connectors")
    assert r.status_code == 401
    assert error_code(r) == "not_authenticated"


async def test_connectors_summary_lists_every_integration_disconnected(authed):
    from app.integrations import INTEGRATIONS

    r = await authed.get("/api/v1/connectors")
    assert r.status_code == 200
    rows = r.json()
    assert [row["id"] for row in rows] == [i.id for i in INTEGRATIONS]
    assert all(row["connected"] is False and row["account"] is None for row in rows)
