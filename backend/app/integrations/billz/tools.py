"""AI tools over BILLZ. Reading is free; adding a customer is gated (the user approves it first).

Sales and receipts are fiscal operations: the assistant never creates them (docs/plans/crm-integrations-plan.md).
"""

from app.ai.tools import Tool, fn_schema
from app.integrations.billz import client as bz
from app.integrations.billz import schemas as S
from app.integrations.billz.client import ID

_DATE = {"type": "string", "description": "YYYY-MM-DD (Tashkent time). Default: today. Period at most 366 days."}
_SHOPS = {"type": "array", "items": {"type": "string", "format": "uuid"}, "maxItems": S.SHOP_IDS_MAX,
          "description": "Optional shop ids (UUIDs) from billz_list_shops; default: all shops."}
_PAGE = {"type": "integer", "minimum": 1, "maximum": S.PAGE_MAX, "description": "Page number, from `next_page`."}
_QUERY = {"type": "string", "maxLength": S.SEARCH_MAX}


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
    S.parse_args(S.NoArgs, a)
    shops = await bz.list_shops(uid)
    return shops or "No shops found in BILLZ (or the key can't see any)."


async def _search_products(uid: int, a: dict):
    x = S.parse_args(S.SearchProductsArgs, a)
    return _trim_products(await bz.list_products(uid, q=x.query, page=x.page, limit=20,
                                                 include_empty=x.include_out_of_stock))


async def _low_stock(uid: int, a: dict):
    x = S.parse_args(S.LowStockArgs, a)
    res = await bz.low_stock(uid, threshold=x.threshold, shop_name=x.shop_name)
    if not res["items"]:
        return f"No products at or below that stock level (checked {res['scanned']} products)."
    return res


async def _search_clients(uid: int, a: dict):
    x = S.parse_args(S.SearchClientsArgs, a)
    return await bz.list_clients(uid, q=x.query, page=x.page, limit=20)


async def _get_client(uid: int, a: dict):
    x = S.parse_args(S.GetClientArgs, a)
    return await bz.get_client(uid, x.client_id)


async def _list_debts(uid: int, a: dict):
    x = S.parse_args(S.ListDebtsArgs, a)
    return await bz.list_debts(uid, status=x.status, q=x.query, page=x.page, limit=30)


async def _debt_stats(uid: int, a: dict):
    S.parse_args(S.NoArgs, a)
    return await bz.debt_stats(uid)


async def _list_sales(uid: int, a: dict):
    x = S.parse_args(S.ListSalesArgs, a)
    start, end = x.period()
    return await bz.list_sales(uid, start=start, end=end, shop_ids=x.shop_ids, order_type=x.order_type,
                               page=x.page, limit=30)


async def _sales_totals(uid: int, a: dict):
    x = S.parse_args(S.SalesTotalsArgs, a)
    start, end = x.period()
    return await bz.sales_totals(uid, start=start, end=end, shop_ids=x.shop_ids)


async def _sales_by_shop(uid: int, a: dict):
    x = S.parse_args(S.SalesByShopArgs, a)
    start, end = x.period()
    return await bz.sales_by_shop(uid, start=start, end=end, detalization=x.detalization, shop_ids=x.shop_ids,
                                  currency=x.currency)


async def _product_sales(uid: int, a: dict):
    x = S.parse_args(S.ProductSalesArgs, a)
    start, end = x.period()
    return await bz.product_sales(uid, start=start, end=end, shop_ids=x.shop_ids, limit=x.limit)


async def _create_client(uid: int, a: dict):
    x = S.parse_args(S.CreateClientArgs, a)
    return await bz.create_client(uid, x.first_name, last_name=x.last_name, phone_number=x.phone_number,
                                  date_of_birth=x.date_of_birth, gender=x.gender)


def _create_client_summary(a: dict) -> tuple[str, str]:
    # The runner passes the args already normalised by `validate=` (phone in E.164, ISO date).
    name = " ".join(str(a[k]) for k in ("first_name", "last_name") if a.get(k))
    lines = [f"Name: {name}"] + [f"{label}: {a[k]}" for k, label in (
        ("phone_number", "Phone"), ("date_of_birth", "Birthday"), ("gender", "Gender")) if a.get(k)]
    return ("Add a customer to BILLZ", "\n".join(lines))


TOOLS: list[Tool] = [
    Tool(ID, fn_schema("billz_list_shops", "List the company's shops in BILLZ (id, name, address).", {}, []),
         _list_shops, validate=S.validator(S.NoArgs)),
    Tool(ID, fn_schema(
        "billz_search_products",
        "Search BILLZ products by name, SKU or barcode, with stock and retail price in each shop (20 per page).",
        {"query": {**_QUERY, "description": "Name, SKU or barcode. Empty = all products."},
         "include_out_of_stock": {"type": "boolean", "description": "Default true."},
         "page": _PAGE}, []),
        _search_products, validate=S.validator(S.SearchProductsArgs)),
    Tool(ID, fn_schema(
        "billz_low_stock", "Find BILLZ products that are running out: stock at or below a threshold.",
        {"threshold": {"type": "number", "minimum": 0, "maximum": S.THRESHOLD_MAX, "description": "Default 3."},
         "shop_name": {"type": "string", "maxLength": S.SHOP_NAME_MAX,
                       "description": "Optional: check one shop (part of its name)."}}, []),
        _low_stock, validate=S.validator(S.LowStockArgs)),
    Tool(ID, fn_schema(
        "billz_search_clients",
        "Find BILLZ customers by name or phone; shows cashback balance and last purchase date.",
        {"query": _QUERY, "page": _PAGE}, []), _search_clients, validate=S.validator(S.SearchClientsArgs)),
    Tool(ID, fn_schema(
        "billz_get_client",
        "One BILLZ customer: phones, total purchases, debt, cashback balance, visits, notes and open debts.",
        {"client_id": {"type": "string", "format": "uuid", "description": "Customer id (UUID)."}}, ["client_id"]), _get_client, validate=S.validator(S.GetClientArgs)),
    Tool(ID, fn_schema(
        "billz_list_debts", "List customer debts in BILLZ with amount, paid, what's left and the due date.",
        {"status": {"type": "string", "enum": ["unpaid", "overdue", "partial_paid", "fully_paid"]},
         "query": {**_QUERY, "description": "Customer name or phone."},
         "page": _PAGE}, []), _list_debts, validate=S.validator(S.ListDebtsArgs)),
    Tool(ID, fn_schema("billz_debt_stats",
                       "Totals over all BILLZ customer debts: how much is owed, paid, overdue, number of debtors.",
                       {}, []), _debt_stats, validate=S.validator(S.NoArgs)),
    Tool(ID, fn_schema(
        "billz_list_sales",
        "List BILLZ receipts (sales, returns, exchanges) in a period with shop, customer, seller, total and payments.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS,
         "order_type": {"type": "string", "enum": ["SALE", "RETURN", "EXCHANGE"]},
         "page": _PAGE}, []), _list_sales, validate=S.validator(S.ListSalesArgs)),
    Tool(ID, fn_schema(
        "billz_sales_totals",
        "BILLZ sales totals for a period: gross sales, items sold and returned, and money by payment type.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS}, []), _sales_totals, validate=S.validator(S.SalesTotalsArgs)),
    Tool(ID, fn_schema(
        "billz_sales_by_shop",
        "BILLZ summary report per shop and per day/week/month: sales, profit, receipts, returns, average receipt.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS,
         "detalization": {"type": "string", "enum": ["day", "week", "month", "year"], "description": "Default day."},
         "currency": {"type": "string", "pattern": "^[A-Z]{3}$", "description": "e.g. UZS or USD"}}, []), _sales_by_shop, validate=S.validator(S.SalesByShopArgs)),
    Tool(ID, fn_schema(
        "billz_product_sales", "BILLZ sales by product for a period: quantity sold, net sales, profit, stock left.",
        {"start_date": _DATE, "end_date": _DATE, "shop_ids": _SHOPS,
         "limit": {"type": "integer", "minimum": 1, "maximum": S.PRODUCT_SALES_MAX,
                   "description": "Rows, default 30, max 100."}}, []), _product_sales, validate=S.validator(S.ProductSalesArgs)),
    Tool(ID, fn_schema(
        "billz_create_client", "Add a new customer to BILLZ. The user is asked to approve it first.",
        {"first_name": {"type": "string", "maxLength": S.NAME_MAX, "description": "Letters only."},
         "last_name": {"type": "string", "maxLength": S.NAME_MAX},
         "phone_number": {"type": "string", "description": "International format, e.g. +998901234567"},
         "date_of_birth": {"type": "string", "description": "YYYY-MM-DD, not in the future"},
         "gender": {"type": "string", "enum": ["male", "female"]}}, ["first_name"]),
        _create_client, gated=True, summarize=_create_client_summary,
        validate=S.validator(S.CreateClientArgs)),
]
