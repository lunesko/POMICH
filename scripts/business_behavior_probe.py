"""Copy to each checkout's tests/ directory and run explicitly with pytest.

Business observations use synthetic users and an independent temporary SQLite DB.
Only booleans go into the report; IDs and response bodies are not exported.
"""

import json
import os
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot import order_store as store, runtime_store as sql
from bot.fastapi_app import app
from tests.helpers import use_temp_store, verified_customer
from tests.test_business_logic import accept, complete, session, two_offered_orders


@pytest.fixture
def isolated_store(monkeypatch, tmp_path):
    use_temp_store(monkeypatch, tmp_path)
    for key in ("TELEGRAM_BOT_TOKEN", "POMICH_CUSTOMER_BOT_TOKEN", "POMICH_PROVIDER_BOT_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("POMICH_SKIP_LOCAL_ENV", "1")
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "sql")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'behavior.db'}")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "synthetic-business-provider-secret")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "synthetic-business-customer-secret")

    def deny_network(*args, **kwargs):
        raise RuntimeError("External sockets are disabled for the behavior probe")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
    sql.reset_runtime_store_for_tests()
    yield
    sql.reset_runtime_store_for_tests()


def test_capture_order_behavior(isolated_store):
    verified_customer("behavior-probe-customer")
    headers = session("customer", "behavior-probe-customer")
    payload = {"service": "battery", "customerCoordinates": {"lat": 48.62, "lng": 22.28},
        "serviceDetails": {"version": 1, "service": "battery", "answers": {"symptom": "unknown", "help": "unknown"}}}
    with TestClient(app) as client:
        def submit(key):
            response = client.post("/api/orders", headers={**headers, "Idempotency-Key": key}, json=payload)
            return response.json() if response.status_code == 201 else {}

        first = submit("pomich-probe-first")
        second = submit("pomich-probe-repeat")
        first_id = first.get("id")
        result = {
            "duplicate_reuses_order": bool(first_id and second.get("id") == first_id),
            "duplicate_keeps_one_order": bool(first_id and len(store.load_orders()) == 1),
        }
        if first_id:
            store.update_order_status(first_id, "cancelled")
            replay = submit("pomich-probe-repeat")
            third = submit("pomich-probe-new")
            result["cancelled_replay_stays_cancelled"] = (
                replay.get("id") == first_id and replay.get("status") == "cancelled")
            third_id = third.get("id")
            result["new_intent_creates_order"] = bool(third_id and third_id != first_id)
            for order in store.load_orders():
                if order["status"] == "searching":
                    store.update_order_status(order["id"], "cancelled")

    orders, offers = two_offered_orders()
    accept(offers[0])
    complete(orders[0]["id"])
    accept(offers[1])
    before = store.get_provider_profile("p1")
    store.update_provider_order_status("p1", orders[0]["id"], "completed")
    store.update_order_status(orders[0]["id"], "completed")
    after = store.get_provider_profile("p1")
    result["completion_keeps_assignment"] = (
        before.get("assignedOrderId") == after.get("assignedOrderId") == orders[1]["id"]
        and after.get("status") == "busy")
    result["completion_keeps_counter"] = (
        before.get("ordersCompleted", 0) == after.get("ordersCompleted", 0))
    Path(os.environ["POMICH_BEHAVIOR_OUTPUT"]).write_text(json.dumps(result), encoding="utf-8")
