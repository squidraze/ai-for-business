"""AI tools over RetailCRM. Creating orders/customers, changing a status and adding a note are gated."""

from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from app.ai.tools import Tool, fn_schema
from app.integrations.retailcrm import client as crm
from app.integrations.retailcrm import schemas as s
from app.integrations.retailcrm.client import ID


def _parse(model: type[BaseModel], a: Any) -> Any:
    """Validate the model's arguments; on failure return the error text (no provider call is made)."""
    try:
        return model.model_validate(a if isinstance(a, dict) else {})
    except ValidationError as e:
        return s.tool_args_error(e)


async def _list_orders(uid: int, a: dict):
    p = _parse(s.ListOrdersArgs, a)
    if isinstance(p, str):
        return p
    return await crm.list_orders(uid, q=p.query, page=p.page, number=p.number, customer=p.customer,
                                 statuses=p.status, created_from=p.created_from, created_to=p.created_to)


async def _get_order(uid: int, a: dict):
    p = _parse(s.GetOrderArgs, a)
    if isinstance(p, str):
        return p
    if p.order_id:
        return await crm.get_order(uid, p.order_id)
    if p.number:
        return await crm.find_order_by_number(uid, p.number)
    return "Error: pass order_id (internal id) or number."


async def _order_statuses(uid: int, a: dict):
    return await crm.list_statuses(uid)


async def _search_customers(uid: int, a: dict):
    p = _parse(s.SearchArgs, a)
    if isinstance(p, str):
        return p
    return await crm.search_customers(uid, q=p.query, page=p.page)


async def _get_customer(uid: int, a: dict):
    p = _parse(s.CustomerIdArgs, a)
    if isinstance(p, str):
        return p
    return await crm.get_customer(uid, p.customer_id)


async def _search_products(uid: int, a: dict):
    p = _parse(s.SearchArgs, a)
    if isinstance(p, str):
        return p
    return await crm.search_products(uid, q=p.query, page=p.page)


async def _create_order(uid: int, a: dict):
    p = _parse(s.CreateOrderArgs, a)
    if isinstance(p, str):
        return p
    items = [{"offer_id": i.offer_id, "product_name": i.product_name, "quantity": i.quantity, "price": i.price}
             for i in p.items]
    return await crm.create_order(uid, first_name=p.first_name, last_name=p.last_name, phone=p.phone,
                                  email=p.email, customer_id=p.customer_id, items=items or None, status=p.status,
                                  customer_comment=p.customer_comment, manager_comment=p.manager_comment,
                                  site=p.site)


async def _change_status(uid: int, a: dict):
    p = _parse(s.ChangeStatusArgs, a)
    if isinstance(p, str):
        return p
    return await crm.change_order_status(uid, p.order_id, p.status, comment=p.comment)


async def _add_note(uid: int, a: dict):
    p = _parse(s.NoteArgs, a)
    if isinstance(p, str):
        return p
    return await crm.add_customer_note(uid, p.customer_id, p.text)


async def _create_customer(uid: int, a: dict):
    p = _parse(s.CreateCustomerArgs, a)
    if isinstance(p, str):
        return p
    return await crm.create_customer(uid, first_name=p.first_name, last_name=p.last_name, phone=p.phone,
                                     email=p.email, site=p.site)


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


_PAGE_ARG = {"type": "integer", "description": "Page number, 1 to 1000 (20 per page); use `next` of the previous page."}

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
        _list_orders, validate=s.validator_for(s.ListOrdersArgs)),
    Tool(ID, fn_schema(
        "retailcrm_get_order",
        "Get one RetailCRM order with items, prices, delivery, comments and the customer id.",
        {"order_id": {"type": "string", "description": "Internal order id (the `id` field)."},
         "number": {"type": "string", "description": "Or the order number shown to people."}}, []),
        _get_order, validate=s.validator_for(s.GetOrderArgs)),
    Tool(ID, fn_schema("retailcrm_order_statuses",
                       "List the RetailCRM order statuses (code, name, group); needed to change a status.", {}, []),
         _order_statuses),
    Tool(ID, fn_schema(
        "retailcrm_search_customers", "Find RetailCRM customers by name or phone (or list them without a query).",
        {"query": {"type": "string"}, "page": _PAGE_ARG}, []),
        _search_customers, validate=s.validator_for(s.SearchArgs)),
    Tool(ID, fn_schema(
        "retailcrm_get_customer",
        "Get one RetailCRM customer with phones, totals, notes and recent orders.",
        {"customer_id": {"type": "string", "description": "Internal customer id."}}, ["customer_id"]),
        _get_customer, validate=s.validator_for(s.CustomerIdArgs)),
    Tool(ID, fn_schema(
        "retailcrm_search_products",
        "Search the RetailCRM catalogue by product name or article: offers with offer_id, price and stock quantity.",
        {"query": {"type": "string"}, "page": _PAGE_ARG}, []),
        _search_products, validate=s.validator_for(s.SearchArgs)),
    Tool(ID, fn_schema(
        "retailcrm_create_order",
        "Create an order in RetailCRM. Link an existing customer by customer_id or give the buyer's name and phone. "
        "Items take offer_id from retailcrm_search_products, or a free product_name. The user approves it first.",
        {"customer_id": {"type": "string"}, "first_name": {"type": "string"}, "last_name": {"type": "string"},
         "phone": {"type": "string"}, "email": {"type": "string"},
         "items": {"type": "array", "description": "Up to 50 items; each needs offer_id or product_name.",
                   "items": {"type": "object", "properties": {
                       "offer_id": {"type": "string", "description": "Numeric offer id from retailcrm_search_products."},
                       "product_name": {"type": "string", "description": "Free product name, up to 255 characters."},
                       "quantity": {"type": "number", "description": "More than 0; default 1."},
                       "price": {"type": "number", "description": "Unit price, 0 or more."}}}},
         "status": {"type": "string", "description": "Optional initial status code."},
         "customer_comment": {"type": "string"}, "manager_comment": {"type": "string"},
         "site": {"type": "string", "description": "Store code; only needed when the key has several stores."}}, []),
        _create_order, gated=True, summarize=_order_summary,
        validate=s.validator_for(s.CreateOrderArgs)),
    Tool(ID, fn_schema(
        "retailcrm_change_order_status",
        "Move a RetailCRM order to another status (code from retailcrm_order_statuses). Approval required.",
        {"order_id": {"type": "string", "description": "Internal order id."},
         "status": {"type": "string", "description": "Target status code."},
         "comment": {"type": "string", "description": "Optional comment for the status change."}},
        ["order_id", "status"]),
        _change_status, gated=True,
        summarize=_summary("Change a RetailCRM order status", ("order_id", "status", "comment")),
        validate=s.validator_for(s.ChangeStatusArgs)),
    Tool(ID, fn_schema(
        "retailcrm_add_customer_note", "Add a note to a RetailCRM customer (1 to 2000 characters). Approval required.",
        {"customer_id": {"type": "string"}, "text": {"type": "string"}}, ["customer_id", "text"]),
        _add_note, gated=True,
        summarize=_summary("Add a note in RetailCRM", ("customer_id", "text")),
        validate=s.validator_for(s.NoteArgs)),
    Tool(ID, fn_schema(
        "retailcrm_create_customer", "Create a customer in RetailCRM. Approval required.",
        {"first_name": {"type": "string"}, "last_name": {"type": "string"}, "phone": {"type": "string"},
         "email": {"type": "string"},
         "site": {"type": "string", "description": "Store code; only needed when the key has several stores."}},
        ["first_name"]),
        _create_customer, gated=True,
        summarize=_summary("Create a RetailCRM customer", ("first_name", "last_name", "phone", "email", "site")),
        validate=s.validator_for(s.CreateCustomerArgs)),
]
