from __future__ import annotations

import time

import httpx
import pytest

from wa_mcp import accounts, schedule
from wa_mcp.config import Settings, resolve_storage


@pytest.fixture
async def login_client(tmp_path, monkeypatch):
    monkeypatch.delenv("WA_DATABASE_URL", raising=False)
    accounts._failures.clear()
    settings = Settings(host="127.0.0.1", port=0, login_user="ana",
                        login_password="correct horse")
    storage = resolve_storage("", tmp_path)

    from asgi_lifespan import LifespanManager
    from wa_mcp.app import create_app

    app = create_app(settings, storage)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            from wa_mcp.app import RT

            # An unpaired server lets browsers through to the pairing page.
            monkeypatch.setattr(RT.wa, "self_jid", "919000000013@s.whatsapp.net")
            yield c


HTML = {"Accept": "text/html"}


async def test_protected_page_shows_the_login_form(login_client):
    r = await login_client.get("/", headers=HTML)
    assert r.status_code == 401
    assert 'action="/login"' in r.text and 'name="password"' in r.text


async def test_wrong_password_is_refused_and_sets_no_cookie(login_client):
    r = await login_client.post("/login", data={"username": "ana", "password": "nope"})
    assert r.status_code == 401
    assert "set-cookie" not in r.headers


async def test_right_password_opens_the_api_with_the_cookie(login_client):
    r = await login_client.post(
        "/login", data={"username": "ana", "password": "correct horse"})
    assert r.status_code == 303 and "HttpOnly" in r.headers["set-cookie"]
    cookie = r.headers["set-cookie"].split(";")[0]
    ok = await login_client.get("/api/status", headers={"cookie": cookie})
    assert ok.status_code == 200
    login_client.cookies.clear()
    assert (await login_client.get("/api/status")).status_code == 401


async def test_five_failures_lock_the_client_out(login_client):
    for _ in range(accounts.MAX_FAILURES):
        await login_client.post("/login", data={"username": "ana", "password": "x"})
    r = await login_client.post(
        "/login", data={"username": "ana", "password": "correct horse"})
    assert r.status_code == 429


class FakeStore:
    def __init__(self):
        self.kv = {}

    async def get_kv(self, k):
        return self.kv.get(k)

    async def put_kv(self, k, v):
        self.kv[k] = dict(v)

    async def list_kv(self, prefix):
        return [k for k in self.kv if k.startswith(prefix)]


class FakeWA:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail
        self.sync = type("S", (), {"state": type("T", (), {"ready": True})()})()

    async def send_text(self, jid, text, reply_to):
        if self.fail:
            raise RuntimeError("offline")
        self.sent.append((jid, text))
        return {"message_id": "m1"}


def runtime(wa):
    return type("R", (), {"store": FakeStore(), "wa": wa})()


def test_parse_when_accepts_offsets_and_delays():
    assert schedule.parse_when("2030-01-01T00:00:00+00:00") == 1893456000
    assert schedule.parse_when(in_minutes=2, now=100) == 220
    with pytest.raises(ValueError):
        schedule.parse_when("tomorrow")
    with pytest.raises(ValueError):
        schedule.parse_when()


async def test_due_message_is_sent_once():
    rt = runtime(FakeWA())
    now = time.time()
    await schedule.add(rt.store, "1@s.whatsapp.net", "hi", now + 5, now=now)
    assert await schedule.run_due(rt, now=now + 1) == 0
    assert await schedule.run_due(rt, now=now + 6) == 1
    assert await schedule.run_due(rt, now=now + 7) == 0
    assert rt.wa.sent == [("1@s.whatsapp.net", "hi")]


async def test_stale_message_is_missed_not_sent():
    rt = runtime(FakeWA())
    now = time.time()
    await schedule.add(rt.store, "1@s.whatsapp.net", "hi", now + 5, now=now)
    await schedule.run_due(rt, now=now + schedule.GRACE + 60)
    assert rt.wa.sent == []
    assert (await schedule.list_rows(rt.store))[0]["status"] == "missed"


async def test_failure_is_recorded_and_not_retried():
    rt = runtime(FakeWA(fail=True))
    now = time.time()
    await schedule.add(rt.store, "1@s.whatsapp.net", "hi", now + 1, now=now)
    await schedule.run_due(rt, now=now + 2)
    row = (await schedule.list_rows(rt.store))[0]
    assert row["status"] == "failed" and "offline" in row["error"]


async def test_cancel_only_works_on_pending():
    store = FakeStore()
    now = time.time()
    row = await schedule.add(store, "1@s.whatsapp.net", "hi", now + 60, now=now)
    await schedule.cancel(store, row["id"])
    with pytest.raises(ValueError):
        await schedule.cancel(store, row["id"])


async def test_past_time_and_empty_text_are_rejected():
    store = FakeStore()
    with pytest.raises(ValueError):
        await schedule.add(store, "j", "hi", time.time() - 5)
    with pytest.raises(ValueError):
        await schedule.add(store, "j", "  ", time.time() + 60)
