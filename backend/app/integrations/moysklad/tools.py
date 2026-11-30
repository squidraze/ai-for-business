"""AI tools over МойСклад. Reads are free; creating an order or a counterparty is gated (approval first)."""

from app.ai.tools import Tool, fn_schema
from app.integrations.moysklad import client as ms
from app.integrations.moysklad.client import ID
from app.integrations.moysklad.schemas import (
    CreateCounterpartyArgs,
    CreateOrderArgs,
    DashboardArgs,
    GetOrderArgs,
    ListOrdersArgs,
    SalesReportArgs,
    SearchArgs,
    StockArgs,
    parse_tool_args,
    tool_validator,
)

_DATE = {"type": "string", "description": "YYYY-MM-DD"}


# Every tool validates its arguments (written by the model) through schemas.py: `validate=` runs before the
# approval card and before the call (app.ai.tools.Tool.check), and the impl parses them again (cheap, and
# safe if an impl is ever called directly). A bad argument never reaches МойСклад.


async def _stock(uid: int, a: dict):
    args = parse_tool_args(StockArgs, a)
    res = await ms.list_stock(uid, q=args.query, offset=args.offset, limit=50, only_in_stock=args.only_in_stock)
    if not res["items"]:
        return "No products found in МойСклад" + (f" for “{args.query}”." if args.query else ".")
    return res


async def _search_counterparties(uid: int, a: dict):
    args = parse_tool_args(SearchArgs, a)
    res = await ms.search_counterparties(uid, q=args.query, offset=args.offset, limit=20)
    if not res["items"]:
        return "No counterparties found in МойСклад" + (f" for “{args.query}”." if args.query else ".")
    return res


async def _list_orders(uid: int, a: dict):
    args = parse_tool_args(ListOrdersArgs, a)
    res = await ms.list_orders(uid, q=args.query, offset=args.offset, limit=50,
                               date_from=args.date_from, date_to=args.date_to)
    if not res["items"]:
        return "No customer orders found in МойСклад for these conditions."
    return res


async def _get_order(uid: int, a: dict):
    return await ms.get_order(uid, parse_tool_args(GetOrderArgs, a).order_id)


async def _sales_report(uid: int, a: dict):
    args = parse_tool_args(SalesReportArgs, a)
    res = await ms.sales_report(uid, date_from=args.date_from, date_to=args.date_to)
    if not res["products_counted"]:
        return f"No sales in МойСклад from {res['period']['from']} to {res['period']['to']}."
    return res


async def _dashboard(uid: int, a: dict):
    return await ms.dashboard(uid, parse_tool_args(DashboardArgs, a).period)


async def _create_counterparty(uid: int, a: dict):
    args = parse_tool_args(CreateCounterpartyArgs, a)
    return await ms.create_counterparty(uid, args.name, phone=args.phone, email=args.email, inn=args.inn,
                                        company_type=args.company_type, address=args.address,
                                        description=args.description)


async def _create_order(uid: int, a: dict):
    args = parse_tool_args(CreateOrderArgs, a)
    positions = [p.model_dump(exclude={"name"}) for p in args.positions]
    return await ms.create_order(uid, args.agent_id, positions, description=args.description)


def _counterparty_summary(a: dict) -> tuple[str, str]:
    keys = (("Name", "name"), ("Phone", "phone"), ("Email", "email"), ("INN", "inn"),
            ("Type", "company_type"), ("Address", "address"), ("Note", "description"))
    return "Create a МойСклад counterparty", "\n".join(f"{label}: {a[k]}" for label, k in keys if a.get(k))


def _order_summary(a: dict) -> tuple[str, str]:
    name = a.get("agent_name")
    lines = [f"Customer: {name} ({a.get('agent_id')})" if name else f"Customer: {a.get('agent_id')}"]
    for p in a.get("positions") or []:
        if not isinstance(p, dict):
            continue
        price = f" × {p['price']}" if p.get("price") not in (None, "") else " × default price"
        lines.append(f"• {p.get('name') or p.get('id')}: {p.get('quantity')}{price}")
    if a.get("description"):
        lines.append(f"Comment: {a['description']}")
    return "Create a МойСклад customer order", "\n".join(lines)


TOOLS: list[Tool] = [
    Tool(ID, fn_schema(
        "moysklad_stock",
        "Search goods in МойСклад with their stock: on hand (stock), reserved, in transit, available (quantity), "
        "sale price and cost. Returns product `id` and `type`, needed to create an order. 50 per page.",
        {"query": {"type": "string", "description": "Part of the product name. Empty = all goods."},
         "only_in_stock": {"type": "boolean", "description": "Only goods with positive stock."},
         "offset": {"type": "integer", "description": "Paging: the `next` value of the previous page."}}, []),
        _stock, validate=tool_validator(StockArgs)),
    Tool(ID, fn_schema(
        "moysklad_search_counterparties",
        "Find МойСклад counterparties (customers, suppliers) by name, phone, email or INN. "
        "Returns their `id`, needed to create an order.",
        {"query": {"type": "string", "description": "Name, phone, email or INN. Empty = recently changed."},
         "offset": {"type": "integer"}}, []),
        _search_counterparties, validate=tool_validator(SearchArgs)),
    Tool(ID, fn_schema(
        "moysklad_list_orders",
        "List МойСклад customer orders, newest first, with status, customer, sum, paid and shipped sums. 50 per page.",
        {"query": {"type": "string", "description": "Optional search: order number, customer, comment."},
         "date_from": _DATE, "date_to": _DATE, "offset": {"type": "integer"}}, []),
        _list_orders, validate=tool_validator(ListOrdersArgs)),
    Tool(ID, fn_schema("moysklad_get_order", "Get one МойСклад customer order with its positions (goods, quantity, price).",
                       {"order_id": {"type": "string"}}, ["order_id"]), _get_order,
         validate=tool_validator(GetOrderArgs)),
    Tool(ID, fn_schema(
        "moysklad_sales_report",
        "Sales for a period from the МойСклад profitability report: totals (sales sum, cost, profit, returns, "
        "quantity) and the top products by sales. Default period: the last 30 days.",
        {"date_from": _DATE, "date_to": _DATE}, []),
        _sales_report, validate=tool_validator(SalesReportArgs)),
    Tool(ID, fn_schema(
        "moysklad_dashboard",
        "МойСклад key figures for today, this week or this month: number and sum of sales and orders, "
        "money income, outcome and balance.",
        {"period": {"type": "string", "enum": ["day", "week", "month"]}}, []),
        _dashboard, validate=tool_validator(DashboardArgs)),
    Tool(ID, fn_schema(
        "moysklad_create_counterparty",
        "Create a counterparty (customer) in МойСклад. The user is asked to approve it first.",
        {"name": {"type": "string"}, "phone": {"type": "string"}, "email": {"type": "string"},
         "inn": {"type": "string", "description": "Tax id (INN / STIR)."},
         "company_type": {"type": "string", "enum": ["individual", "entrepreneur", "legal",
                                                     "individualUZ", "entrepreneurUZ", "legalUZ"]},
         "address": {"type": "string"}, "description": {"type": "string"}}, ["name"]),
        _create_counterparty, gated=True, summarize=_counterparty_summary,
        validate=tool_validator(CreateCounterpartyArgs)),
    Tool(ID, fn_schema(
        "moysklad_create_order",
        "Create a customer order in МойСклад for a counterparty with goods. Find the customer id with "
        "moysklad_search_counterparties and product ids/types with moysklad_stock first. Approval required.",
        {"agent_id": {"type": "string", "description": "Counterparty id."},
         "agent_name": {"type": "string", "description": "Counterparty name, shown to the user on the approval card."},
         "positions": {"type": "array", "items": {"type": "object", "properties": {
             "id": {"type": "string", "description": "Product id from moysklad_stock."},
             "type": {"type": "string", "enum": ["product", "variant", "service", "bundle"]},
             "name": {"type": "string", "description": "Product name, shown on the approval card."},
             "quantity": {"type": "number"},
             "price": {"type": "number", "description": "Unit price in the account currency; omit for the product's sale price."},
         }, "required": ["id", "quantity"]}},
         "description": {"type": "string", "description": "Order comment."}}, ["agent_id", "positions"]),
        _create_order, gated=True, summarize=_order_summary,
        validate=tool_validator(CreateOrderArgs)),
]
