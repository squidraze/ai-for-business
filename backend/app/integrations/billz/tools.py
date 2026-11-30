"""AI tools over BILLZ. Reading is free; adding a customer is gated (the user approves it first).

Sales and receipts are fiscal operations: the assistant never creates them (docs/plans/crm-integrations-plan.md).
"""

from app.ai.tools import Tool, fn_schema
from app.integrations.billz import client as bz
from app.integrations.billz.client import ID

_DATE = {"type": "string", "description": "YYYY-MM-DD (Tashkent time). Default: today."}
_SHOPS = {"type": "array", "items": {"type": "string"},
          "description": "Optional shop ids from billz_list_shops; default: all shops."}


def _shop_ids(a: dict) -> list[str] | None:
    v = a.get("shop_ids")
    if isinstance(v, str):
        v = [v]
    return [str(x) for x in v if x] if isinstance(v, list) else None


def _trim_products(res: dict) -> dict:
    """Compact product rows for the model: no images, stock and price per shop side by side."""
    items = []
    for p in res.get("items") or []:
        prices = {x.get("shop_id"): x for x in p.get("prices") or []}
        shops = []
        for s in p.get("stocks") or []:
            pr = prices.get(s.get("shop_id")) or {}
            shops.append({"shop": s.get("shop_name"), "qty": s.get("qty"), "price": pr.get("price"),
                          "promo_price": pr.get("promo_price"), "currency": pr.get("currency")})
        items.append({"id": p.get("id"), "name": p.get("name"), "sku": p.get("sku"), "barcode": p.get("barcode"),
                      "brand": p.get("brand"), "unit": p.get("unit"), "total_stock": p.get("total_stock"),
                      "price": p.get("price"), "currency": p.get("currency"), "shops": shops})
    return {"items": items, "next_page": res.get("next"), "total": res.get("total")}


async def _list_shops(uid: int, a: dict):
    shops = await bz.list_shops(uid)
    return shops or "No shops found in BILLZ (or the key can't see any)."


async def _search_products(uid: int, a: dict):
    return _trim_products(await bz.list_products(uid, q=a.get("query") or None, page=int(a.get("page") or 1),
                                                 limit=20, include_empty=a.get("include_out_of_stock") is not False))


async def _low_stock(uid: int, a: dict):
    res = await bz.low_stock(uid, threshold=float(a.get("threshold") if a.get("threshold") is not None else 3),
                             shop_name=a.get("shop_name") or None)
    if not res["items"]:
        return f"No products at or below that stock level (checked {res['scanned']} products)."
    return res


async def _search_clients(uid: int, a: dict):
    return await bz.list_clients(uid, q=str(a.get("query") or ""), page=int(a.get("page") or 1), limit=20)


async def _get_client(uid: int, a: dict):
    return await bz.get_client(uid, str(a["client_id"]))


async def _list_debts(uid: int, a: dict):
    return await bz.list_debts(uid, status=a.get("status") or None, q=a.get("query") or None,
                               page=int(a.get("page") or 1), limit=30)


async def _debt_stats(uid: int, a: dict):
    return await bz.debt_stats(uid)


async def _list_sales(uid: int, a: dict):
    return await bz.list_sales(uid, start=a.get("start_date"), end=a.get("end_date"), shop_ids=_shop_ids(a),
                               order_type=a.get("order_type") or None, page=int(a.get("page") or 1), limit=30)


async def _sales_totals(uid: int, a: dict):
    return await bz.sales_totals(uid, start=a.get("start_date"), end=a.get("end_date"), shop_ids=_shop_ids(a))


async def _sales_by_shop(uid: int, a: dict):
    return await bz.sales_by_shop(uid, start=a.get("start_date"), end=a.get("end_date"),
                                  detalization=a.get("detalization") or "day", shop_ids=_shop_ids(a),
                                  currency=a.get("currency") or None)


async def _product_sales(uid: int, a: dict):
    return await bz.product_sales(uid, start=a.get("start_date"), end=a.get("end_date"), shop_ids=_shop_ids(a),
                                  limit=int(a.get("limit") or 30))


async def _create_client(uid: int, a: dict):
    return await bz.create_client(uid, str(a["first_name"]), last_name=a.get("last_name"),
                                  phone_number=a.get("phone_number"), date_of_birth=a.get("date_of_birth"),
                                  gender=a.get("gender"))


def _create_client_summary(a: dict) -> tuple[str, str]:
    name = " ".join(str(a[k]) for k in ("first_name", "last_name") if a.get(k))
    lines = [f"Name: {name}"] + [f"{label}: {a[k]}" for k, label in (
        ("phone_number", "Phone"), ("date_of_birth", "Birthday"), ("gender", "Gender")) if a.get(k)]
    return ("Add a customer to BILLZ", "\n".join(lines))


TOOLS: list[Tool] = [
    Tool(ID, fn_schema("billz_list_shops", "List the company's shops in BILLZ (id, name, address).", {}, []),
         _list_shops),
    Tool(ID, fn_schema(
        "billz_search_products",
        "Search BILLZ products by name, SKU or barcode, with stock and retail price in each shop (20 per page).",
        {"query": {"type": "string", "description": "Name, SKU or barcode. Empty = all products."},
         "include_out_of_stock": {"type": "boolean", "description": "Default true."},
         "page": {"type": "integer", "description": "Page number, from `next_page`."}}, []),
        _search_products),
    Tool(ID, fn_schema(
        "billz_low_stock", "Find BILLZ products that are running out: stock at or below a threshold.",
        {"threshold": {"type": "number", "description": "Default 3."},
         "shop_name": {"type": "string", "description": "Optional: check one shop (part of its name)."}}, []),
        _low_stock),
    Tool(ID, fn_schema(
        "billz_search_clients",
        "Find BILLZ customers by name or phone; shows cashback balance and last purchase date.",
        {"query": {"type": "string"}, "page": {"type": "integer"}}, []), _search_clients),
    Tool(ID, fn_schema(
        "billz_get_client",
        "One BILLZ customer: phones, total purchases, debt, cashback balance, visits, notes and open debts.",
        {"client_id": {"type": "string"}}, ["client_id"]), _get_client),
    Tool(ID, fn_schema(
        "billz_list_debts", "List customer debts in BILLZ with amount, paid, what's left and the due date.",
        {"status": {"type": "string", "enum": ["unpaid", "overdue", "partial_paid", "fully_paid"]},
         "query": {"type": "string", "description": "Customer name or phone."},
         "page": {"type": "integer"}}, []), _list_debts),
    Tool(ID, fn_schema("billz_debt_stats",
                       "Totals over all BILLZ customer debts: how much is owed, paid, overdue, number of debtors.",
                       {}, []), _debt_stats),
    Tool(ID, fn_schema(
        "billz_list_sales",
        "List BILLZ receipts (sales, returns, exchanges) in a period with shop, customer, seller, total and payments.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS,
         "order_type": {"type": "string", "enum": ["SALE", "RETURN", "EXCHANGE"]},
         "page": {"type": "integer"}}, []), _list_sales),
    Tool(ID, fn_schema(
        "billz_sales_totals",
        "BILLZ sales totals for a period: gross sales, items sold and returned, and money by payment type.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS}, []), _sales_totals),
    Tool(ID, fn_schema(
        "billz_sales_by_shop",
        "BILLZ summary report per shop and per day/week/month: sales, profit, receipts, returns, average receipt.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS,
         "detalization": {"type": "string", "enum": ["day", "week", "month", "year"], "description": "Default day."},
         "currency": {"type": "string", "description": "e.g. UZS or USD"}}, []), _sales_by_shop),
    Tool(ID, fn_schema(
        "billz_product_sales", "BILLZ sales by product for a period: quantity sold, net sales, profit, stock left.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS,
         "limit": {"type": "integer", "description": "Rows, default 30, max 100."}}, []), _product_sales),
    Tool(ID, fn_schema(
        "billz_create_client", "Add a new customer to BILLZ. The user is asked to approve it first.",
        {"first_name": {"type": "string"}, "last_name": {"type": "string"},
         "phone_number": {"type": "string", "description": "International format, e.g. +998901234567"},
         "date_of_birth": {"type": "string", "description": "YYYY-MM-DD"},
         "gender": {"type": "string", "enum": ["male", "female"]}}, ["first_name"]),
        _create_client, gated=True, summarize=_create_client_summary),
]
