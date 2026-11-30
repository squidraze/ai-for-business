"""AI tools over RetailCRM. Creating orders/customers, changing a status and adding a note are gated."""

from typing import Callable

from app.ai.tools import Tool, fn_schema
from app.integrations.retailcrm import client as crm
from app.integrations.retailcrm.client import ID


def _page(a: dict) -> int:
    try:
        return max(1, int(a.get("page") or 1))
    except (TypeError, ValueError):
        return 1


async def _list_orders(uid: int, a: dict):
    status = a.get("status")
    statuses = [status] if isinstance(status, str) and status else (status if isinstance(status, list) else None)
    return await crm.list_orders(uid, q=a.get("query") or None, page=_page(a), number=a.get("number") or None,
                                 customer=a.get("customer") or None, statuses=statuses,
                                 created_from=a.get("created_from") or None, created_to=a.get("created_to") or None)


async def _get_order(uid: int, a: dict):
    if a.get("order_id"):
        return await crm.get_order(uid, str(a["order_id"]))
    if a.get("number"):
        return await crm.find_order_by_number(uid, str(a["number"]))
    return "Error: pass order_id (internal id) or number."


async def _order_statuses(uid: int, a: dict):
    return await crm.list_statuses(uid)


async def _search_customers(uid: int, a: dict):
    return await crm.search_customers(uid, q=a.get("query") or None, page=_page(a))


async def _get_customer(uid: int, a: dict):
    return await crm.get_customer(uid, str(a["customer_id"]))


async def _search_products(uid: int, a: dict):
    return await crm.search_products(uid, q=a.get("query") or None, page=_page(a))


async def _create_order(uid: int, a: dict):
    items = a.get("items") if isinstance(a.get("items"), list) else None
    return await crm.create_order(uid, first_name=a.get("first_name"), last_name=a.get("last_name"),
                                  phone=a.get("phone"), email=a.get("email"), customer_id=a.get("customer_id"),
                                  items=items, status=a.get("status"), customer_comment=a.get("customer_comment"),
                                  manager_comment=a.get("manager_comment"), site=a.get("site"))


async def _change_status(uid: int, a: dict):
    return await crm.change_order_status(uid, str(a["order_id"]), str(a["status"]), comment=a.get("comment"))


async def _add_note(uid: int, a: dict):
    return await crm.add_customer_note(uid, str(a["customer_id"]), str(a["text"]))


async def _create_customer(uid: int, a: dict):
    return await crm.create_customer(uid, first_name=str(a["first_name"]), last_name=a.get("last_name"),
                                     phone=a.get("phone"), email=a.get("email"), site=a.get("site"))


def _summary(title: str, keys: tuple[str, ...]) -> Callable[[dict], tuple[str, str]]:
    def f(a: dict) -> tuple[str, str]:
        return (title, "\n".join(f"{k}: {a[k]}" for k in keys if a.get(k) not in (None, "")))

    return f


def _order_summary(a: dict) -> tuple[str, str]:
    lines = [f"{k}: {a[k]}" for k in ("customer_id", "first_name", "last_name", "phone", "email", "status", "site")
             if a.get(k) not in (None, "")]
    for it in a.get("items") or []:
        if isinstance(it, dict):
            name = it.get("product_name") or f"offer {it.get('offer_id')}"
            price = f" × {it['price']}" if it.get("price") not in (None, "") else ""
            lines.append(f"• {name}: {it.get('quantity') or 1}{price}")
    for k in ("customer_comment", "manager_comment"):
        if a.get(k):
            lines.append(f"{k}: {a[k]}")
    return ("Create a RetailCRM order", "\n".join(lines))


_PAGE_ARG = {"type": "integer", "description": "Page number, starting at 1 (20 per page); use `next` of the previous page."}

TOOLS: list[Tool] = [
    Tool(ID, fn_schema(
        "retailcrm_list_orders",
        "List or search RetailCRM orders (20 per page) with number, status, total, customer and date.",
        {"query": {"type": "string", "description": "Optional order number (e.g. 1234A) or customer name / phone."},
         "number": {"type": "string", "description": "Exact order number."},
         "customer": {"type": "string", "description": "Customer name or phone."},
         "status": {"type": "string", "description": "Status code (see retailcrm_order_statuses) or a group code with the -group suffix."},
         "created_from": {"type": "string", "description": "Created on or after, YYYY-MM-DD."},
         "created_to": {"type": "string", "description": "Created on or before, YYYY-MM-DD."},
         "page": _PAGE_ARG}, []),
        _list_orders),
    Tool(ID, fn_schema(
        "retailcrm_get_order",
        "Get one RetailCRM order with items, prices, delivery, comments and the customer id.",
        {"order_id": {"type": "string", "description": "Internal order id (the `id` field)."},
         "number": {"type": "string", "description": "Or the order number shown to people."}}, []),
        _get_order),
    Tool(ID, fn_schema("retailcrm_order_statuses",
                       "List the RetailCRM order statuses (code, name, group); needed to change a status.", {}, []),
         _order_statuses),
    Tool(ID, fn_schema(
        "retailcrm_search_customers", "Find RetailCRM customers by name or phone (or list them without a query).",
        {"query": {"type": "string"}, "page": _PAGE_ARG}, []),
        _search_customers),
    Tool(ID, fn_schema(
        "retailcrm_get_customer",
        "Get one RetailCRM customer with phones, totals, notes and recent orders.",
        {"customer_id": {"type": "string", "description": "Internal customer id."}}, ["customer_id"]),
        _get_customer),
    Tool(ID, fn_schema(
        "retailcrm_search_products",
        "Search the RetailCRM catalogue by product name or article: offers with offer_id, price and stock quantity.",
        {"query": {"type": "string"}, "page": _PAGE_ARG}, []),
        _search_products),
    Tool(ID, fn_schema(
        "retailcrm_create_order",
        "Create an order in RetailCRM. Link an existing customer by customer_id or give the buyer's name and phone. "
        "Items take offer_id from retailcrm_search_products, or a free product_name. The user approves it first.",
        {"customer_id": {"type": "string"}, "first_name": {"type": "string"}, "last_name": {"type": "string"},
         "phone": {"type": "string"}, "email": {"type": "string"},
         "items": {"type": "array", "items": {"type": "object", "properties": {
             "offer_id": {"type": "string"}, "product_name": {"type": "string"},
             "quantity": {"type": "number"}, "price": {"type": "number", "description": "Unit price."}}}},
         "status": {"type": "string", "description": "Optional initial status code."},
         "customer_comment": {"type": "string"}, "manager_comment": {"type": "string"},
         "site": {"type": "string", "description": "Store code; only needed when the key has several stores."}}, []),
        _create_order, gated=True, summarize=_order_summary),
    Tool(ID, fn_schema(
        "retailcrm_change_order_status",
        "Move a RetailCRM order to another status (code from retailcrm_order_statuses). Approval required.",
        {"order_id": {"type": "string", "description": "Internal order id."},
         "status": {"type": "string", "description": "Target status code."},
         "comment": {"type": "string", "description": "Optional comment for the status change."}},
        ["order_id", "status"]),
        _change_status, gated=True,
        summarize=_summary("Change a RetailCRM order status", ("order_id", "status", "comment"))),
    Tool(ID, fn_schema(
        "retailcrm_add_customer_note", "Add a note to a RetailCRM customer (up to 2000 characters). Approval required.",
        {"customer_id": {"type": "string"}, "text": {"type": "string"}}, ["customer_id", "text"]),
        _add_note, gated=True,
        summarize=_summary("Add a note in RetailCRM", ("customer_id", "text"))),
    Tool(ID, fn_schema(
        "retailcrm_create_customer", "Create a customer in RetailCRM. Approval required.",
        {"first_name": {"type": "string"}, "last_name": {"type": "string"}, "phone": {"type": "string"},
         "email": {"type": "string"},
         "site": {"type": "string", "description": "Store code; only needed when the key has several stores."}},
        ["first_name"]),
        _create_customer, gated=True,
        summarize=_summary("Create a RetailCRM customer", ("first_name", "last_name", "phone", "email", "site"))),
]
