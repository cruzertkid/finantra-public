"""Finantra backend API tests.

Covers: dashboard summary, net-worth trend, cash-flow monthly, transactions CRUD,
assets, liabilities, goals (incl PATCH), seed, AI advisor + history,
and calculation correctness (passive income increases FFI, net_worth math).
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://4823241e-3a15-4084-a407-7e4789738ff0.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"


@pytest.fixture(scope="session")
def client():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="session", autouse=True)
def _seed_once(client):
    """Reset to known seed state before tests."""
    r = client.post(f"{API}/seed", timeout=60)
    assert r.status_code == 200, f"seed failed: {r.status_code} {r.text}"
    data = r.json()
    assert data["ok"] is True
    assert data["transactions"] > 0
    assert data["assets"] > 0
    assert data["liabilities"] > 0
    assert data["goals"] > 0
    yield


# ------------------ Root ------------------
def test_root(client):
    r = client.get(f"{API}/")
    assert r.status_code == 200
    assert r.json().get("status") == "ok"


# ------------------ Dashboard ------------------
class TestDashboard:
    def test_summary_shape(self, client):
        r = client.get(f"{API}/dashboard/summary")
        assert r.status_code == 200
        d = r.json()
        assert "net_worth" in d
        nw = d["net_worth"]
        for k in ("total_assets", "total_liabilities", "net_worth", "assets_by_type"):
            assert k in nw
        assert "monthly_cash_flow" in d
        mcf = d["monthly_cash_flow"]
        for k in ("active_income", "passive_income", "total_expense", "net_cash_flow"):
            assert k in mcf
        ffi = d["financial_freedom_index"]
        for k in ("ratio", "percentage", "is_free", "passive_income", "monthly_expense"):
            assert k in ffi
        assert isinstance(ffi["is_free"], bool)
        assert 0 <= ffi["percentage"] <= 100

    def test_net_worth_matches_assets_minus_liabilities(self, client):
        assets = client.get(f"{API}/assets").json()
        liabs = client.get(f"{API}/liabilities").json()
        summary = client.get(f"{API}/dashboard/summary").json()
        total_a = round(sum(float(a["value"]) for a in assets), 2)
        total_l = round(sum(float(l["balance"]) for l in liabs), 2)
        nw = summary["net_worth"]
        assert nw["total_assets"] == total_a
        assert nw["total_liabilities"] == total_l
        assert nw["net_worth"] == round(total_a - total_l, 2)

    def test_net_worth_trend_series(self, client):
        r = client.get(f"{API}/dashboard/net-worth-trend", params={"months": 12})
        assert r.status_code == 200
        d = r.json()
        assert "series" in d and "current" in d
        assert len(d["series"]) == 12
        for p in d["series"]:
            assert "month" in p and "net_worth" in p
        # Last point should equal current net worth
        assert d["series"][-1]["net_worth"] == round(d["current"], 2)

    def test_cash_flow_monthly(self, client):
        r = client.get(f"{API}/dashboard/cash-flow-monthly", params={"months": 6})
        assert r.status_code == 200
        d = r.json()
        assert "series" in d
        assert len(d["series"]) == 6
        for p in d["series"]:
            assert {"month", "active_income", "passive_income", "expense"} <= set(p.keys())


# ------------------ Transactions ------------------
class TestTransactions:
    def test_list(self, client):
        r = client.get(f"{API}/transactions")
        assert r.status_code == 200
        assert isinstance(r.json(), list)
        assert len(r.json()) > 0

    def test_create_passive_income_updates_ffi(self, client):
        # Baseline
        s0 = client.get(f"{API}/dashboard/summary").json()
        base_passive = s0["monthly_cash_flow"]["passive_income"]
        base_ratio = s0["financial_freedom_index"]["ratio"]
        monthly_expense = s0["monthly_cash_flow"]["total_expense"]

        # Add 1,000,000 passive income today
        payload = {
            "type": "income",
            "amount": 1_000_000,
            "category": "TEST_Passive_Income",
            "income_kind": "passive",
            "note": "TEST passive income increment",
        }
        r = client.post(f"{API}/transactions", json=payload)
        assert r.status_code == 200, r.text
        tx = r.json()
        assert tx["type"] == "income"
        assert tx["income_kind"] == "passive"
        assert tx["amount"] == 1_000_000
        assert "id" in tx and isinstance(tx["id"], str)
        tx_id = tx["id"]

        # NOTE: API response returns date=None even though DB stores today's date.
        # This is a response-shape bug (server returns `obj` instead of `doc`).
        # We verify persistence via the list endpoint where the actual date is stored.
        lst = client.get(f"{API}/transactions").json()
        persisted = next((t for t in lst if t["id"] == tx_id), None)
        assert persisted is not None
        assert persisted.get("date"), "DB should have date set (today)"

        # Verify dashboard reflects exact +1,000,000 in passive_income
        s1 = client.get(f"{API}/dashboard/summary").json()
        new_passive = s1["monthly_cash_flow"]["passive_income"]
        assert round(new_passive - base_passive, 2) == 1_000_000.0, (
            f"Expected passive_income +1,000,000, got {new_passive} vs {base_passive}"
        )

        # FFI ratio should update accordingly
        expected_ratio = round(new_passive / monthly_expense, 4) if monthly_expense > 0 else 0
        assert s1["financial_freedom_index"]["ratio"] == expected_ratio
        assert s1["financial_freedom_index"]["ratio"] > base_ratio

        # Cleanup
        rd = client.delete(f"{API}/transactions/{tx_id}")
        assert rd.status_code == 200

    def test_create_income_default_kind_is_active(self, client):
        payload = {
            "type": "income",
            "amount": 500_000,
            "category": "TEST_DefaultActive",
            "note": "TEST default income_kind",
        }
        r = client.post(f"{API}/transactions", json=payload)
        assert r.status_code == 200
        tx = r.json()
        assert tx["income_kind"] == "active"
        client.delete(f"{API}/transactions/{tx['id']}")

    def test_delete_404(self, client):
        r = client.delete(f"{API}/transactions/nonexistent-id-xyz")
        assert r.status_code == 404


# ------------------ Assets ------------------
class TestAssets:
    def test_list_and_create_delete(self, client):
        r = client.get(f"{API}/assets")
        assert r.status_code == 200
        before = len(r.json())

        payload = {"name": "TEST_Aset", "asset_type": "liquid", "value": 5_000_000, "category": "Kas"}
        c = client.post(f"{API}/assets", json=payload)
        assert c.status_code == 200
        created = c.json()
        assert created["name"] == "TEST_Aset"
        assert created["value"] == 5_000_000
        assert created["asset_type"] == "liquid"
        aid = created["id"]

        lst = client.get(f"{API}/assets").json()
        assert any(a["id"] == aid for a in lst)
        assert len(lst) == before + 1

        d = client.delete(f"{API}/assets/{aid}")
        assert d.status_code == 200
        d2 = client.delete(f"{API}/assets/{aid}")
        assert d2.status_code == 404


# ------------------ Liabilities ------------------
class TestLiabilities:
    def test_list_and_create_delete(self, client):
        r = client.get(f"{API}/liabilities")
        assert r.status_code == 200
        payload = {"name": "TEST_Liab", "balance": 2_000_000, "monthly_payment": 200_000, "note": "test"}
        c = client.post(f"{API}/liabilities", json=payload)
        assert c.status_code == 200
        obj = c.json()
        assert obj["name"] == "TEST_Liab"
        assert obj["balance"] == 2_000_000
        lid = obj["id"]
        lst = client.get(f"{API}/liabilities").json()
        assert any(x["id"] == lid for x in lst)
        d = client.delete(f"{API}/liabilities/{lid}")
        assert d.status_code == 200
        assert client.delete(f"{API}/liabilities/{lid}").status_code == 404


# ------------------ Goals ------------------
class TestGoals:
    def test_crud_and_patch(self, client):
        r = client.get(f"{API}/goals")
        assert r.status_code == 200
        payload = {
            "name": "TEST_Goal",
            "kind": "custom",
            "target_amount": 10_000_000,
            "current_amount": 1_000_000,
            "target_year": 2030,
            "note": "test goal",
        }
        c = client.post(f"{API}/goals", json=payload)
        assert c.status_code == 200
        g = c.json()
        assert g["name"] == "TEST_Goal"
        assert g["current_amount"] == 1_000_000
        gid = g["id"]

        # PATCH update current_amount
        u = client.patch(f"{API}/goals/{gid}", json={"current_amount": 4_500_000})
        assert u.status_code == 200, u.text
        upd = u.json()
        assert upd["current_amount"] == 4_500_000
        assert upd["id"] == gid
        # Make sure _id is not leaked
        assert "_id" not in upd

        # Verify persisted via list
        lst = client.get(f"{API}/goals").json()
        match = [x for x in lst if x["id"] == gid]
        assert match and match[0]["current_amount"] == 4_500_000

        # PATCH no fields
        e = client.patch(f"{API}/goals/{gid}", json={})
        assert e.status_code == 400

        # Cleanup
        d = client.delete(f"{API}/goals/{gid}")
        assert d.status_code == 200
        assert client.delete(f"{API}/goals/{gid}").status_code == 404

    def test_seeded_goals_present(self, client):
        goals = client.get(f"{API}/goals").json()
        names = {g["name"] for g in goals}
        assert "Dana Darurat" in names
        assert "Dana Pendidikan Anak" in names
        assert "Dana Pensiun" in names


# ------------------ Seed ------------------
class TestSeed:
    def test_seed_replaces_data(self, client):
        # Add a TEST asset, then re-seed; it should disappear
        c = client.post(f"{API}/assets", json={"name": "TEST_PreSeed", "asset_type": "liquid", "value": 1})
        assert c.status_code == 200
        before_id = c.json()["id"]

        r = client.post(f"{API}/seed")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True

        lst = client.get(f"{API}/assets").json()
        assert not any(a["id"] == before_id for a in lst)
        assert len(lst) >= 5  # seeded assets


# ------------------ AI Advisor ------------------
class TestAdvisor:
    def test_advisor_reply_and_history(self, client):
        session_id = "TEST_session_pytest"
        r = client.post(
            f"{API}/ai/advisor",
            json={"message": "Halo, dalam 1 kalimat singkat: apa itu Financial Freedom Index?", "session_id": session_id},
            timeout=120,
        )
        assert r.status_code == 200, f"AI failed: {r.status_code} {r.text}"
        d = r.json()
        assert "reply" in d
        assert isinstance(d["reply"], str)
        assert len(d["reply"].strip()) > 0
        assert "id" in d

        # History
        h = client.get(f"{API}/ai/history", params={"session_id": session_id})
        assert h.status_code == 200
        hd = h.json()
        assert "messages" in hd
        assert len(hd["messages"]) >= 1
        msg = hd["messages"][-1]
        assert msg["session_id"] == session_id
        assert msg["assistant_message"] == d["reply"]
        assert "_id" not in msg
