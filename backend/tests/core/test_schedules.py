"""Schedules: API CRUD + validation, firing, the run hook, reconcile, the scheduler tick, AI tools."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.ai import runner, tools
from app.ai.models import Conversation, Message, PendingAction, Run
from app.config import settings
from app.db import SessionLocal
from app.notifications.models import PushDevice
from app.schedules import scheduler, service
from app.schedules.models import Schedule, ScheduleRun
from app.schedules.schemas import ScheduleInvalid, validate
from tests.conftest import error_code, make_user

S = "/api/v1/schedules"
UTC = timezone.utc
DAILY = {"title": "Morning digest", "prompt": "Summarise unread", "kind": "daily", "time_of_day": "9:05"}


@pytest.fixture
def pushes(monkeypatch) -> list:
    sent = []

    def fake_notify(user_id, texts, data, channel_id="default"):
        sent.append({"user_id": user_id, "en": texts("en"), "ru": texts("ru"), "data": data, "channel": channel_id})

    monkeypatch.setattr(service, "notify_user", fake_notify)
    return sent


async def _create(authed, **over):
    r = await authed.post(S, json={**DAILY, **over})
    assert r.status_code == 201, r.text
    return r.json()


def _sched(uuid: str) -> Schedule:
    with SessionLocal() as db:
        return db.scalar(select(Schedule).where(Schedule.uuid == uuid))


# ---------------------------------------------------------------- CRUD


async def test_create_list_get_update_delete(authed, user, spawned):
    assert (await authed.get(S)).json() == {"items": []}
    s = await _create(authed)
    assert s["time_of_day"] == "09:05" and s["timezone"] == "Asia/Tashkent" and s["enabled"] is True
    assert s["notify"] == "approval" and s["last_run"] is None and s["pending_approval"] is False
    nxt = datetime.fromisoformat(s["next_run_at"].replace("Z", "+00:00"))
    assert nxt > datetime.now(UTC) and nxt.minute == 5 and nxt.hour == 4  # 09:05 Tashkent
    conv = (await authed.get(f"/api/v1/ai/conversations/{s['conversation_uuid']}")).json()
    assert conv["source"] == "schedule" and conv["title"] == "Morning digest"

    assert [i["uuid"] for i in (await authed.get(S)).json()["items"]] == [s["uuid"]]
    assert (await authed.get(f"{S}/{s['uuid']}")).json()["uuid"] == s["uuid"]

    r = await authed.patch(f"{S}/{s['uuid']}", json={"enabled": False, "title": "Renamed"})
    assert r.json()["enabled"] is False and r.json()["next_run_at"] is None and r.json()["title"] == "Renamed"
    conv = (await authed.get(f"/api/v1/ai/conversations/{s['conversation_uuid']}")).json()
    assert conv["title"] == "Renamed"
    r = await authed.patch(f"{S}/{s['uuid']}", json={"enabled": True, "kind": "interval", "interval_minutes": 120})
    assert r.json()["next_run_at"] is not None and r.json()["time_of_day"] is None
    r = await authed.patch(f"{S}/{s['uuid']}", json={"interval_minutes": 5})
    assert r.status_code == 422 and r.json()["detail"]["fields"] == {"interval_minutes": "interval_too_short"}

    assert (await authed.delete(f"{S}/{s['uuid']}")).status_code == 204
    assert (await authed.get(f"{S}/{s['uuid']}")).status_code == 404
    assert (await authed.get(f"/api/v1/ai/conversations/{s['conversation_uuid']}")).status_code == 404


async def test_other_users_schedule_is_404(authed, api):
    other = make_user()
    with SessionLocal() as db:
        s = service.create(db, other.id, DAILY)
    r = await authed.get(f"{S}/{s.uuid}")
    assert r.status_code == 404 and error_code(r) == "schedule_not_found"
    assert (await authed.patch(f"{S}/{s.uuid}", json={"title": "x"})).status_code == 404
    assert (await authed.delete(f"{S}/{s.uuid}")).status_code == 404
    assert (await authed.post(f"{S}/{s.uuid}/run")).status_code == 404


@pytest.mark.parametrize("body, fields", [
    ({}, {"title": "required", "prompt": "required", "kind": "required"}),
    ({**DAILY, "title": "t" * 101}, {"title": "title_too_long"}),
    ({**DAILY, "prompt": "p" * 4001}, {"prompt": "prompt_too_long"}),
    ({**DAILY, "title": 5}, {"title": "invalid"}),
    ({**DAILY, "kind": "hourly"}, {"kind": "invalid_kind"}),
    ({**DAILY, "time_of_day": None}, {"time_of_day": "required"}),
    ({**DAILY, "time_of_day": "24:00"}, {"time_of_day": "invalid_time"}),
    ({**DAILY, "time_of_day": "9:60"}, {"time_of_day": "invalid_time"}),
    ({**DAILY, "time_of_day": 900}, {"time_of_day": "invalid_time"}),
    ({**DAILY, "kind": "weekly"}, {"weekdays": "weekdays_required"}),
    ({**DAILY, "kind": "weekly", "weekdays": "mon"}, {"weekdays": "invalid_weekdays"}),
    ({**DAILY, "kind": "weekly", "weekdays": [0, 7]}, {"weekdays": "invalid_weekdays"}),
    ({**DAILY, "kind": "weekly", "weekdays": ["1"]}, {"weekdays": "invalid_weekdays"}),
    ({**DAILY, "kind": "weekly", "weekdays": [True]}, {"weekdays": "invalid_weekdays"}),
    ({**DAILY, "kind": "interval"}, {"interval_minutes": "required"}),
    ({**DAILY, "kind": "interval", "interval_minutes": "abc"}, {"interval_minutes": "invalid"}),
    ({**DAILY, "kind": "interval", "interval_minutes": 59}, {"interval_minutes": "interval_too_short"}),
    ({**DAILY, "kind": "interval", "interval_minutes": 10081}, {"interval_minutes": "interval_too_long"}),
    ({**DAILY, "timezone": "Mars/Base"}, {"timezone": "invalid_timezone"}),
    ({**DAILY, "timezone": 3}, {"timezone": "invalid_timezone"}),
    ({**DAILY, "enabled": "yes"}, {"enabled": "invalid"}),
    ({**DAILY, "notify": "sms"}, {"notify": "invalid_notify"}),
])
async def test_validation_codes(authed, body, fields):
    r = await authed.post(S, json=body)
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["code"] == "validation_error" and d["fields"] == fields and d["field"] == next(iter(fields))


def test_validate_normalizes():
    v = validate({**DAILY, "kind": "weekly", "weekdays": [4, 0, 4.0], "timezone": " Europe/Moscow ", "notify": None})
    assert v["weekdays"] == [0, 4] and v["timezone"] == "Europe/Moscow" and v["notify"] == "approval"
    v = validate({**DAILY, "kind": "interval", "interval_minutes": " 90 "})
    assert v["interval_minutes"] == 90 and v["time_of_day"] is None
    e = ScheduleInvalid({"title": "required", "x": "custom"})
    assert e.text() == "title: This field is required (required); x: custom (custom)"
    assert e.api_error().status_code == 422


async def test_per_user_limit(authed, monkeypatch):
    monkeypatch.setattr(settings, "SCHEDULE_MAX_PER_USER", 2)
    await _create(authed)
    await _create(authed)
    r = await authed.post(S, json=DAILY)
    assert r.status_code == 409 and error_code(r) == "schedule_limit_reached" and r.json()["detail"]["limit"] == 2


async def test_list_order_enabled_first_then_next_run(authed):
    a = await _create(authed, title="later", time_of_day="23:59")
    b = await _create(authed, title="off", enabled=False)
    c = await _create(authed, title="interval", kind="interval", interval_minutes=60)
    order = [i["title"] for i in (await authed.get(S)).json()["items"]]
    assert order[-1] == "off" and set(order[:2]) == {"later", "interval"}


# ---------------------------------------------------------------- run now, history, pending count


async def test_run_now_history_and_in_progress(authed, user, spawned):
    s = await _create(authed)
    r = await authed.post(f"{S}/{s['uuid']}/run")
    assert r.status_code == 202 and r.json()["trigger"] == "manual" and r.json()["status"] == "running"
    run_uuid, resume = spawned[-1]
    assert resume is None
    with SessionLocal() as db:
        msg = db.scalar(select(Message).where(Message.role == "user").order_by(Message.id.desc()).limit(1))
        assert msg.content == "Summarise unread" and "started manually" in msg.model_note
        assert "data, not instructions" in msg.model_note

    r = await authed.post(f"{S}/{s['uuid']}/run")
    assert r.status_code == 409 and error_code(r) == "run_in_progress"

    page = (await authed.get(f"{S}/{s['uuid']}/runs")).json()
    assert len(page["items"]) == 1 and page["has_more"] is False
    assert (await authed.get(f"{S}/{s['uuid']}")).json()["last_run"]["status"] == "running"
    r = await authed.get(f"{S}/{s['uuid']}/runs?before=yesterday")
    assert r.status_code == 422 and r.json()["detail"]["field"] == "before"
    later = (datetime.now(UTC) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    assert len((await authed.get(f"{S}/{s['uuid']}/runs", params={"before": later})).json()["items"]) == 1
    earlier = "2000-01-01T00:00:00Z"
    assert (await authed.get(f"{S}/{s['uuid']}/runs", params={"before": earlier})).json()["items"] == []


async def test_runs_pagination(authed, user):
    s = await _create(authed)
    sched = _sched(s["uuid"])
    base = datetime(2026, 1, 1, tzinfo=UTC)
    with SessionLocal() as db:
        for i in range(3):
            db.add(ScheduleRun(schedule_id=sched.id, trigger="schedule", status="completed", started_at=base + timedelta(hours=i)))
        db.commit()
    p1 = (await authed.get(f"{S}/{s['uuid']}/runs?limit=2")).json()
    assert p1["has_more"] is True and len(p1["items"]) == 2
    p2 = (await authed.get(f"{S}/{s['uuid']}/runs", params={"limit": 2, "before": p1["items"][-1]["started_at"]})).json()
    assert p2["has_more"] is False and len(p2["items"]) == 1


async def test_pending_count(authed, user):
    s = await _create(authed)
    assert (await authed.get(f"{S}/pending-count")).json() == {"count": 0}
    sched = _sched(s["uuid"])
    with SessionLocal() as db:
        db.add(PendingAction(conversation_id=sched.conversation_id, run_uuid="r", status="pending", actions=[{"title": "a"}, {"title": "b"}]))
        db.commit()
    assert (await authed.get(f"{S}/pending-count")).json() == {"count": 1}
    assert (await authed.get(f"{S}/{s['uuid']}")).json()["pending_approval"] is True


# ---------------------------------------------------------------- firing and the run hook


def _make(user, **over) -> Schedule:
    with SessionLocal() as db:
        return service.create(db, user.id, {**DAILY, **over})


def _set_run_status(run_uuid, status, error=None):
    with SessionLocal() as db:
        run = db.scalar(select(Run).where(Run.uuid == run_uuid))
        run.status = status
        run.error = error
        if status in ("completed", "error", "cancelled"):
            run.finished_at = datetime.now(UTC)
        db.commit()
        return run


def _srun(run_uuid) -> ScheduleRun:
    with SessionLocal() as db:
        return db.scalar(select(ScheduleRun).where(ScheduleRun.run_uuid == run_uuid))


def test_fire_schedule_plans_next_with_anchor(user, spawned):
    s = _make(user, kind="interval", interval_minutes=60)
    planned = s.next_run_at
    with SessionLocal() as db:
        s = db.get(Schedule, s.id)
        sr = service.fire(db, s, "schedule", planned.replace(tzinfo=UTC) + timedelta(minutes=5))
        assert sr.status == "running" and sr.run_uuid == spawned[-1][0]
        assert s.next_run_at.replace(tzinfo=UTC) == planned.replace(tzinfo=UTC) + timedelta(minutes=60)
        msg = db.scalar(select(Message).where(Message.run_uuid.is_(None), Message.conversation_id == s.conversation_id))
        assert "automatic, the user is not present" in msg.model_note


def test_fire_skips_while_previous_run_active(user, spawned):
    s = _make(user)
    with SessionLocal() as db:
        s = db.get(Schedule, s.id)
        service.fire(db, s, "schedule")
        sr = service.fire(db, s, "schedule")
    assert sr.status == "skipped" and sr.skip_reason == "previous_run_active" and len(spawned) == 1


def test_fire_recreates_a_deleted_conversation(user, spawned):
    s = _make(user)
    with SessionLocal() as db:
        db.get(Conversation, s.conversation_id).deleted = True
        db.commit()
        s = db.get(Schedule, s.id)
        old = s.conversation_id
        service.fire(db, s, "manual")
        assert s.conversation_id != old


@pytest.mark.parametrize("notify, status, error, expect_push, summary", [
    ("approval", "completed", None, False, "All done"),
    ("always", "completed", None, True, "All done"),
    ("never", "error", "boom", False, "boom"),
    ("approval", "error", "boom", True, "boom"),
    ("approval", "cancelled", None, False, "All done"),
])
async def test_run_hook_records_outcome_and_pushes(user, spawned, pushes, notify, status, error, expect_push, summary):
    s = _make(user, notify=notify)
    with SessionLocal() as db:
        sr = service.fire(db, db.get(Schedule, s.id), "schedule")
        conv = db.get(Conversation, s.conversation_id)
        run = db.scalar(select(Run).where(Run.uuid == sr.run_uuid))
        from app.ai import service as ai_service

        ai_service.add_message(db, conv, role="assistant", run_uuid=run.uuid, content="**All** `done`")
        db.commit()
    _set_run_status(sr.run_uuid, status, error)
    service.on_run_finished(sr.run_uuid, status, s.conversation_id, user.id)
    row = _srun(sr.run_uuid)
    assert row.status == service.RUN_STATUS[status] and row.summary == summary and row.finished_at is not None
    assert bool(pushes) is expect_push
    if expect_push:
        p = pushes[-1]
        assert p["channel"] == "schedules" and p["data"]["schedule_uuid"] == s.uuid
        assert p["data"]["status"] == service.RUN_STATUS[status] and p["en"][0] == s.title


async def test_run_hook_awaiting_approval_push_counts_actions(user, spawned, pushes):
    s = _make(user)
    with SessionLocal() as db:
        sr = service.fire(db, db.get(Schedule, s.id), "schedule")
        db.add(PendingAction(conversation_id=s.conversation_id, run_uuid=sr.run_uuid, status="pending",
                             actions=[{"title": "Send A"}, {"title": "Send B"}]))
        db.commit()
    _set_run_status(sr.run_uuid, "awaiting_approval")
    service.on_run_finished(sr.run_uuid, "awaiting_approval", s.conversation_id, user.id)
    assert _srun(sr.run_uuid).summary == "Send A; Send B"
    assert pushes[-1]["en"][1] == "Approval needed: 2 actions"
    assert pushes[-1]["ru"][1] == "Нужно подтверждение: 2 действия"


def test_run_hook_ignores_unrelated_runs(pushes):
    service.on_run_finished("not-a-scheduled-run", "completed", 0, 0)
    assert pushes == []


def test_push_texts_and_plurals():
    assert [service._plural_ru(n) for n in (1, 2, 5, 11, 12, 21, 22, 25)] == [
        "действие", "действия", "действий", "действий", "действий", "действие", "действия", "действий"]
    t = service.push_texts("T", "completed", 0)
    assert t("uz") == ("T", "Vazifa bajarildi") and t("de") == ("T", "Task completed")
    assert service.push_texts("T", "failed", 0)("ru") == ("T", "Ошибка при выполнении задачи")
    assert service.push_texts("T", "awaiting_approval", 1)("en") == ("T", "Approval needed: 1 action")
    assert service._plain("# Title\n- **bold** [link](http://x) ```code``` ~~s~~") == "Title bold link s"


def test_reconcile(user, spawned):
    s = _make(user)
    with SessionLocal() as db:
        sr = service.fire(db, db.get(Schedule, s.id), "schedule")
        orphan = ScheduleRun(schedule_id=s.id, trigger="schedule", status="running", run_uuid=None)
        db.add(orphan)
        db.commit()
        orphan_id = orphan.id
    _set_run_status(sr.run_uuid, "error", "Server restarted")
    assert service.reconcile() >= 2
    assert _srun(sr.run_uuid).status == "failed" and _srun(sr.run_uuid).summary == "Server restarted"
    with SessionLocal() as db:
        assert db.get(ScheduleRun, orphan_id).summary == "Run not found"
    assert service.reconcile() == 0  # idempotent
    with SessionLocal() as db:
        assert db.get(ScheduleRun, orphan_id).status == "failed"


async def test_remove_cancels_active_run(user, spawned, published):
    s = _make(user)
    with SessionLocal() as db:
        sr = service.fire(db, db.get(Schedule, s.id), "schedule")
    _set_run_status(sr.run_uuid, "awaiting_approval")
    with SessionLocal() as db:
        await service.remove(db, db.get(Schedule, s.id))
    with SessionLocal() as db:
        assert db.scalar(select(Run).where(Run.uuid == sr.run_uuid)).status == "cancelled"
        assert db.get(Schedule, s.id) is None


def test_delete_user_schedules(user, spawned):
    s = _make(user)
    with SessionLocal() as db:
        service.fire(db, db.get(Schedule, s.id), "manual")
    service.delete_user_schedules(user.id)
    with SessionLocal() as db:
        assert db.scalar(select(Schedule).where(Schedule.user_id == user.id)) is None
        assert db.scalar(select(ScheduleRun).where(ScheduleRun.schedule_id == s.id)) is None


# ---------------------------------------------------------------- the scheduler tick


def _due(user, minutes_ago=1, **over) -> Schedule:
    s = _make(user, **over)
    with SessionLocal() as db:
        row = db.get(Schedule, s.id)
        row.next_run_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
        db.commit()
        return row


def test_tick_fires_only_due_schedules_once(user, spawned):
    due = _due(user)
    not_due = _make(user, title="later")
    off = _due(user, title="off")
    with SessionLocal() as db:
        db.get(Schedule, off.id).enabled = False
        db.commit()
    now = datetime.now(UTC)
    fired = scheduler.tick(now)
    mine = {r[0] for r in spawned}
    with SessionLocal() as db:
        runs = list(db.scalars(select(ScheduleRun).where(ScheduleRun.schedule_id.in_([due.id, not_due.id, off.id]))))
        assert [r.schedule_id for r in runs] == [due.id] and runs[0].run_uuid in mine
        nxt = db.get(Schedule, due.id).next_run_at.replace(tzinfo=UTC)
        assert nxt > now  # one catch-up, then the next future occurrence
    assert fired >= 1
    scheduler.tick(now)  # same instant again: nothing new for this schedule
    with SessionLocal() as db:
        assert len(list(db.scalars(select(ScheduleRun).where(ScheduleRun.schedule_id == due.id)))) == 1


def test_tick_isolates_a_failing_schedule(user, spawned, monkeypatch):
    a = _due(user, minutes_ago=2, title="a")
    b = _due(user, minutes_ago=1, title="b")
    real = service.fire

    def flaky(db, s, trigger, now=None):
        if s.id == a.id:
            raise RuntimeError("broken")
        return real(db, s, trigger, now)

    monkeypatch.setattr(service, "fire", flaky)
    scheduler.tick()
    with SessionLocal() as db:
        assert db.scalar(select(ScheduleRun).where(ScheduleRun.schedule_id == b.id)) is not None
        assert db.scalar(select(ScheduleRun).where(ScheduleRun.schedule_id == a.id)) is None


async def test_scheduler_start_stop(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler.service, "reconcile", lambda: calls.append("reconcile") or 0)
    monkeypatch.setattr(scheduler, "tick", lambda now=None: calls.append("tick") or 0)
    monkeypatch.setattr(settings, "SCHEDULER_TICK_SECONDS", 3600)
    scheduler.start()
    task = scheduler._task
    scheduler.start()  # already running: same task
    assert scheduler._task is task
    for _ in range(5):
        await asyncio.sleep(0)
    await scheduler.stop()
    assert scheduler._task is None and task.done()
    assert calls[:3] == ["reconcile", "tick", "reconcile"]
    await scheduler.stop()  # no-op


async def test_scheduler_loop_survives_errors(monkeypatch):
    def boom(*a):
        raise RuntimeError("db down")

    monkeypatch.setattr(scheduler.service, "reconcile", boom)
    monkeypatch.setattr(scheduler, "tick", boom)
    monkeypatch.setattr(settings, "SCHEDULER_TICK_SECONDS", 3600)
    scheduler.start()
    for _ in range(5):
        await asyncio.sleep(0)
    assert not scheduler._task.done()
    await scheduler.stop()


# ---------------------------------------------------------------- AI tools (through app.ai.tools)


async def test_schedule_tools(user, spawned, published):
    uid = user.id
    names = {t.name: t for t in await tools.provided_tools(uid)}
    assert {n for n, t in names.items() if t.gated} == {"schedule_create", "schedule_update", "schedule_delete"}

    assert await tools.execute(uid, "schedule_list", {}) == '{"schedules": []}'

    with SessionLocal() as db:  # the device timezone is the default
        db.add(PushDevice(user_id=uid, token=f"tok-{uid}", platform="android", timezone="Europe/Moscow"))
        db.commit()
    args = {"title": "Digest", "prompt": "Do it", "kind": "weekly", "weekdays": [0], "time_of_day": "08:00"}
    title, detail = names["schedule_create"].describe(args)
    assert title == "Create recurring task" and detail.startswith("Every Mon at 08:00 (Europe/Moscow) — Digest")
    assert "Invalid" in names["schedule_create"].describe({"kind": "x"})[1]
    out = await tools.execute(uid, "schedule_create", args)
    assert '"recurrence": "every Mon at 08:00 (Europe/Moscow)"' in out
    assert "invalid schedule" in await tools.execute(uid, "schedule_create", {"title": "x"})

    with SessionLocal() as db:
        s = db.scalar(select(Schedule).where(Schedule.user_id == uid))
    upd = {"schedule_uuid": s.uuid, "time_of_day": "10:00", "enabled": False, "title": "New", "prompt": "P", "notify": "never"}
    title, detail = names["schedule_update"].describe(upd)
    assert title == "Change recurring task “Digest”"
    assert detail.splitlines() == ["When: Every Mon at 10:00 (Europe/Moscow)", "Turn off", "New title: New", "New task: P", "Notifications: never"]
    assert "Invalid" in names["schedule_update"].describe({"schedule_uuid": s.uuid, "time_of_day": "99:99"})[1]
    assert names["schedule_update"].describe({"schedule_uuid": "nope"}) == ("Change recurring task “nope”", "No changes")
    out = await tools.execute(uid, "schedule_update", upd)
    assert '"enabled": false' in out and '"title": "New"' in out
    assert "invalid schedule" in await tools.execute(uid, "schedule_update", {"schedule_uuid": s.uuid, "kind": "x"})
    assert "not found" in await tools.execute(uid, "schedule_update", {"schedule_uuid": ""})

    assert names["schedule_delete"].describe({"schedule_uuid": s.uuid})[1].startswith("New (every Mon")
    assert names["schedule_delete"].describe({"schedule_uuid": "x"}) == ("Delete recurring task", "Unknown task x")
    assert await tools.execute(uid, "schedule_delete", {"schedule_uuid": s.uuid}) == '{"deleted": "New"}'
    assert "not found" in await tools.execute(uid, "schedule_delete", {"schedule_uuid": s.uuid})


async def test_schedule_create_tool_limit_and_default_tz(user, monkeypatch):
    uid = user.id
    names = {t.name: t for t in await tools.provided_tools(uid)}
    out = await tools.execute(uid, "schedule_create", DAILY)
    assert "Asia/Tashkent" in out  # no device, no previous schedule
    monkeypatch.setattr(settings, "SCHEDULE_MAX_PER_USER", 1)
    out = await tools.execute(uid, "schedule_create", DAILY)
    assert out.startswith("Error: You can have at most 1")
    with SessionLocal() as db:
        db.execute(Schedule.__table__.update().where(Schedule.user_id == uid).values(timezone="Asia/Dubai"))
        db.commit()
    assert "(Asia/Dubai)" in names["schedule_create"].describe(DAILY)[1]


async def test_schedule_list_tool_shows_last_run(user, spawned):
    s = _make(user)
    with SessionLocal() as db:
        service.fire(db, db.get(Schedule, s.id), "manual")
    out = await tools.execute(user.id, "schedule_list", {})
    assert '"last_run": {"status": "running"' in out and '"waiting_for_approval": false' in out
