"""
Tests for restocking recommendation and restock order endpoints.
"""
from datetime import datetime, timedelta

import pytest

import mock_data


@pytest.fixture(autouse=True)
def reset_restock_orders():
    """Restock orders live in memory; keep tests independent."""
    mock_data.restock_orders.clear()
    yield
    mock_data.restock_orders.clear()


class TestRecommendations:
    def test_zero_budget_returns_nothing(self, client):
        data = client.get("/api/restocking/recommendations", params={"budget": 0}).json()
        assert data["items"] == []
        assert data["total_cost"] == 0

    def test_never_exceeds_budget(self, client):
        for budget in (500, 5000, 25000, 100000, 500000):
            data = client.get("/api/restocking/recommendations", params={"budget": budget}).json()
            assert data["total_cost"] <= budget
            assert data["remaining_budget"] == pytest.approx(budget - data["total_cost"], abs=0.01)

    def test_excludes_overstocked_and_decreasing_items(self, client):
        data = client.get("/api/restocking/recommendations", params={"budget": 500000}).json()
        skus = {i["sku"] for i in data["items"]}
        assert "PSU-501" not in skus  # on-hand (420) exceeds forecast (252)
        # MTR-304 is unstocked but demand is decreasing, so it must not be recommended
        assert "MTR-304" not in skus
        assert all(i["trend"] != "decreasing" for i in data["items"])

    def test_increasing_items_ranked_first(self, client):
        items = client.get("/api/restocking/recommendations", params={"budget": 500000}).json()["items"]
        trends = [i["trend"] for i in items]
        rank = {"increasing": 0, "stable": 1, "decreasing": 2}
        assert [rank[t] for t in trends] == sorted(rank[t] for t in trends)

    def test_partial_fill_when_budget_is_tight(self, client):
        data = client.get("/api/restocking/recommendations", params={"budget": 1000}).json()
        assert data["items"]
        first = data["items"][0]
        assert first["quantity"] < first["forecasted_demand"] - first["quantity_on_hand"]
        assert data["total_cost"] <= 1000

    def test_negative_budget_rejected(self, client):
        assert client.get("/api/restocking/recommendations", params={"budget": -1}).status_code == 422

    def test_missing_budget_rejected(self, client):
        assert client.get("/api/restocking/recommendations").status_code == 422


class TestRestockOrders:
    def test_create_order_prices_server_side_and_uses_longest_lead_time(self, client):
        # FLT-405 (Actuators, 18d, $6.40) and SNR-420 (Sensors, 7d, $22.50)
        body = {"items": [{"sku": "FLT-405", "quantity": 10}, {"sku": "SNR-420", "quantity": 2}]}
        response = client.post("/api/restock-orders", json=body)
        assert response.status_code == 201
        order = response.json()
        assert order["status"] == "Submitted"
        assert order["total_value"] == pytest.approx(10 * 6.40 + 2 * 22.50)
        assert order["lead_time_days"] == 18
        placed = datetime.fromisoformat(order["order_date"])
        assert datetime.fromisoformat(order["expected_delivery"]) == placed + timedelta(days=18)

    def test_submitted_order_is_listed_newest_first(self, client):
        client.post("/api/restock-orders", json={"items": [{"sku": "FLT-405", "quantity": 1}]})
        second = client.post("/api/restock-orders", json={"items": [{"sku": "SNR-420", "quantity": 1}]}).json()
        listed = client.get("/api/restock-orders").json()
        assert len(listed) == 2
        assert listed[0]["id"] == second["id"]

    def test_unknown_sku_rejected(self, client):
        response = client.post("/api/restock-orders", json={"items": [{"sku": "NOPE-1", "quantity": 1}]})
        assert response.status_code == 400

    def test_duplicate_sku_rejected(self, client):
        body = {"items": [{"sku": "FLT-405", "quantity": 1}, {"sku": "FLT-405", "quantity": 2}]}
        assert client.post("/api/restock-orders", json=body).status_code == 400

    @pytest.mark.parametrize("body", [
        {"items": []},
        {"items": [{"sku": "FLT-405", "quantity": 0}]},
        {"items": [{"sku": "FLT-405", "quantity": -5}]},
    ])
    def test_invalid_payload_rejected(self, client, body):
        assert client.post("/api/restock-orders", json=body).status_code == 422
        assert client.get("/api/restock-orders").json() == []
