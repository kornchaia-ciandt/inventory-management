from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime, timedelta
from typing import List, Optional
from pydantic import BaseModel, Field
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders, lead_times, restock_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str
    # Needed by restocking; not every forecast record is guaranteed to carry them
    category: Optional[str] = None
    unit_cost: Optional[float] = None

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

class RestockItem(BaseModel):
    sku: str
    name: str
    category: str
    trend: str
    forecasted_demand: int
    quantity_on_hand: int
    quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int

class RestockRecommendations(BaseModel):
    budget: float
    total_cost: float
    remaining_budget: float
    items: List[RestockItem]

class RestockOrderLine(BaseModel):
    sku: str
    quantity: int = Field(gt=0)

class RestockOrderRequest(BaseModel):
    items: List[RestockOrderLine] = Field(min_length=1)

class RestockOrder(BaseModel):
    id: str
    order_number: str
    items: List[dict]
    status: str
    order_date: str
    lead_time_days: int
    expected_delivery: str
    total_value: float

# Restocking helpers
TREND_RANK = {'increasing': 0, 'stable': 1, 'decreasing': 2}

def get_stock_on_hand(sku: str) -> int:
    """Total on-hand across all warehouses; 0 if the SKU is not stocked"""
    return sum(i["quantity_on_hand"] for i in inventory_items if i["sku"] == sku)

def get_lead_time(category: Optional[str]) -> int:
    """Lead time in days for a category (fallback to the slowest known lead time)"""
    return lead_times.get(category, max(lead_times.values()))

def build_restock_candidates() -> list:
    """Forecast items that need restocking, priority-ranked.

    Need = forecasted_demand - on-hand stock. Items with no shortfall, without a
    unit cost, or with decreasing demand (no reason to buy more) are skipped. Rank: increasing trend first, then the largest
    shortfall relative to forecast (most exposed first), then SKU for stability.
    """
    candidates = []
    for f in demand_forecasts:
        if f.get("unit_cost") is None or f["trend"] == "decreasing":
            continue
        on_hand = get_stock_on_hand(f["item_sku"])
        shortfall = f["forecasted_demand"] - on_hand
        if shortfall <= 0:
            continue
        candidates.append({**f, "quantity_on_hand": on_hand, "shortfall": shortfall})
    candidates.sort(key=lambda c: (
        TREND_RANK.get(c["trend"], 3),
        -(c["shortfall"] / c["forecasted_demand"]),
        c["item_sku"],
    ))
    return candidates

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

@app.get("/api/restocking/recommendations", response_model=RestockRecommendations)
def get_restock_recommendations(budget: float = Query(..., ge=0)):
    """Recommend forecast items to restock within the given budget.

    Walks the priority-ranked candidates and fills greedily. If an item's full
    shortfall does not fit in the remaining budget, buys the affordable number of
    whole units (partial fill) instead of skipping it. Later, cheaper items can
    still be bought with whatever budget remains.
    """
    remaining = round(budget, 2)
    items = []
    for c in build_restock_candidates():
        affordable = int(remaining // c["unit_cost"])
        quantity = min(c["shortfall"], affordable)
        if quantity <= 0:
            continue
        line_total = round(quantity * c["unit_cost"], 2)
        remaining = round(remaining - line_total, 2)
        items.append({
            "sku": c["item_sku"],
            "name": c["item_name"],
            "category": c["category"],
            "trend": c["trend"],
            "forecasted_demand": c["forecasted_demand"],
            "quantity_on_hand": c["quantity_on_hand"],
            "quantity": quantity,
            "unit_cost": c["unit_cost"],
            "line_total": line_total,
            "lead_time_days": get_lead_time(c["category"]),
        })
    total_cost = round(sum(i["line_total"] for i in items), 2)
    return {"budget": budget, "total_cost": total_cost,
            "remaining_budget": round(budget - total_cost, 2), "items": items}

@app.post("/api/restock-orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: RestockOrderRequest):
    """Submit a restocking order.

    Prices and lead times are always taken from the server-side catalog, never
    from the client. Order lead time is the longest lead time among its items,
    since the order is only complete when the slowest item arrives.
    """
    catalog = {f["item_sku"]: f for f in demand_forecasts if f.get("unit_cost") is not None}
    skus = [line.sku for line in request.items]
    if len(set(skus)) != len(skus):
        raise HTTPException(status_code=400, detail="Duplicate SKU in order")

    lines = []
    for line in request.items:
        f = catalog.get(line.sku)
        if not f:
            raise HTTPException(status_code=400, detail=f"Unknown SKU: {line.sku}")
        lines.append({
            "sku": line.sku,
            "name": f["item_name"],
            "quantity": line.quantity,
            "unit_price": f["unit_cost"],
            "lead_time_days": get_lead_time(f["category"]),
        })

    now = datetime.now().replace(microsecond=0)
    lead_time_days = max(l["lead_time_days"] for l in lines)
    number = len(restock_orders) + 1
    order = {
        "id": f"RST-{number}",
        "order_number": f"RST-{now.year}-{number:04d}",
        "items": lines,
        "status": "Submitted",
        "order_date": now.isoformat(),
        "lead_time_days": lead_time_days,
        "expected_delivery": (now + timedelta(days=lead_time_days)).isoformat(),
        "total_value": round(sum(l["quantity"] * l["unit_price"] for l in lines), 2),
    }
    restock_orders.append(order)
    return order

@app.get("/api/restock-orders", response_model=List[RestockOrder])
def get_restock_orders():
    """Get submitted restock orders, newest first"""
    return list(reversed(restock_orders))

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

if __name__ == "__main__":
    import os
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8001)))
