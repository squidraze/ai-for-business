"""AI tools over the Bitrix24 CRM. Every create / update / comment is gated: the user approves it first."""

from typing import Callable

from pydantic import BaseModel, ValidationError

from app.ai.tools import Tool, fn_schema
from app.integrations.bitrix24 import client as bx
from app.integrations.bitrix24 import schemas as s
from app.integrations.bitrix24.client import ID
from app.integrations.errors import IntegrationError


def _args(model: type[BaseModel], a) -> BaseModel:
    """Validate the model's arguments with the same rules as the HTTP API. A bad value comes back
    to the model as text (`Error: … failed: phone: Enter a valid phone number`), with no portal call."""
    if a is None:
        a = {}
    if not isinstance(a, dict):
        raise IntegrationError(400, f"{ID}_invalid_request", "Arguments must be a JSON object")
    try:
        return model.model_validate(a)
    except ValidationError as e:
        raise IntegrationError(400, f"{ID}_invalid_request", s.describe_errors(e)) from None


def _validator(model: type[BaseModel]) -> Callable[[dict], dict]:
    """`Tool(validate=)`: runs before the approval card is built, so the card shows normalised values
    (USD, +998901112233…) and invalid args never reach the user or the portal."""
    return lambda a: _args(model, a).model_dump()


async def _list_deals(uid: int, a: dict):
    v = _args(s.ListDealsArgs, a)
    return await bx.list_deals(uid, q=v.query, start=v.start, stage=v.stage_id)


async def _get_deal(uid: int, a: dict):
    return await bx.get_deal(uid, _args(s.GetDealArgs, a).deal_id)


async def _list_leads(uid: int, a: dict):
    v = _args(s.ListLeadsArgs, a)
    return await bx.list_leads(uid, q=v.query, start=v.start)


async def _get_lead(uid: int, a: dict):
    return await bx.get_lead(uid, _args(s.GetLeadArgs, a).lead_id)


async def _search_contacts(uid: int, a: dict):
    return await bx.search_contacts(uid, _args(s.SearchArgs, a).query)


async def _search_companies(uid: int, a: dict):
    return await bx.search_companies(uid, _args(s.SearchArgs, a).query)


async def _deal_stages(uid: int, a: dict):
    return await bx.deal_stages(uid, _args(s.DealStagesArgs, a).category_id)


async def _list_tasks(uid: int, a: dict):
    v = _args(s.ListTasksArgs, a)
    return await bx.list_tasks(uid, q=v.query, only_mine=v.only_mine)


async def _create_lead(uid: int, a: dict):
    v = _args(s.CreateLeadArgs, a)
    return await bx.create_lead(uid, v.title, name=v.name, phone=v.phone, email=v.email,
                                comments=v.comments, opportunity=v.opportunity)


async def _create_deal(uid: int, a: dict):
    v = _args(s.CreateDealArgs, a)
    return await bx.create_deal(uid, v.title, opportunity=v.opportunity, currency=v.currency,
                                stage_id=v.stage_id, contact_id=v.contact_id,
                                company_id=v.company_id, comments=v.comments)


async def _update_deal(uid: int, a: dict):
    v = _args(s.UpdateDealArgs, a)
    return await bx.update_deal(uid, v.deal_id, {k: getattr(v, k) for k in s.UPDATABLE})


async def _add_comment(uid: int, a: dict):
    v = _args(s.AddCommentArgs, a)
    return await bx.add_comment(uid, v.entity, v.entity_id, v.text)


async def _create_task(uid: int, a: dict):
    v = _args(s.CreateTaskArgs, a)
    return await bx.create_task(uid, v.title, description=v.description, deadline=v.deadline)


def _summary(title: str, keys: tuple[str, ...]) -> Callable[[dict], tuple[str, str]]:
    def f(a: dict) -> tuple[str, str]:
        return (title, "\n".join(f"{k}: {a[k]}" for k in keys if a.get(k) not in (None, "")))

    return f


# Limits are stated in words only: JSON-schema keywords like pattern / maxLength are not accepted by
# every OpenAI-compatible provider. The real check is the pydantic model in schemas.py.
_ID = {"type": "string", "description": "Numeric id."}
_QUERY = {"type": "string", "description": f"Up to {s.QUERY_MAX} characters."}
_START = {"type": "integer", "description": "Paging offset (0 or more): the `next` value of the previous page."}
_STAGE = {"type": "string", "description": "Stage id from bitrix_deal_stages, e.g. NEW or C3:PREPARATION."}
_TITLE = {"type": "string", "description": f"Up to {s.TITLE_MAX} characters."}
_LONG = {"type": "string", "description": f"Up to {s.COMMENT_MAX} characters."}
_AMOUNT = {"type": "number", "description": "Amount, 0 or more."}
_CURRENCY = {"type": "string", "description": "ISO 4217 code, e.g. UZS, USD, RUB."}

TOOLS: list[Tool] = [
    Tool(ID, fn_schema(
        "bitrix_list_deals",
        "List or search Bitrix24 CRM deals, most recently changed first (50 per page), with stage, amount and assignee.",
        {"query": {**_QUERY, "description": "Optional text contained in the deal title."},
         "stage_id": {**_STAGE, "description": "Optional stage id (see bitrix_deal_stages)."},
         "start": _START}, []),
        _list_deals, validate=_validator(s.ListDealsArgs)),
    Tool(ID, fn_schema("bitrix_get_deal", "Get one Bitrix24 deal with its contact, company and timeline comments.",
                       {"deal_id": _ID}, ["deal_id"]), _get_deal, validate=_validator(s.GetDealArgs)),
    Tool(ID, fn_schema("bitrix_list_leads", "List or search Bitrix24 CRM leads, most recently changed first.",
                       {"query": {**_QUERY, "description": "Optional text contained in the lead title."},
                        "start": _START}, []), _list_leads, validate=_validator(s.ListLeadsArgs)),
    Tool(ID, fn_schema("bitrix_get_lead", "Get one Bitrix24 lead with its timeline comments.",
                       {"lead_id": _ID}, ["lead_id"]), _get_lead, validate=_validator(s.GetLeadArgs)),
    Tool(ID, fn_schema("bitrix_search_contacts", "Find Bitrix24 CRM contacts by first name, last name, phone or email.",
                       {"query": _QUERY}, ["query"]), _search_contacts, validate=_validator(s.SearchArgs)),
    Tool(ID, fn_schema("bitrix_search_companies", "Find Bitrix24 CRM companies by name.",
                       {"query": _QUERY}, ["query"]), _search_companies, validate=_validator(s.SearchArgs)),
    Tool(ID, fn_schema("bitrix_deal_stages", "List the deal pipeline stages (id and name); needed to move a deal.",
                       {"category_id": {"type": "string", "description": "Pipeline id, default 0 (the main one)."}}, []),
         _deal_stages, validate=_validator(s.DealStagesArgs)),
    Tool(ID, fn_schema("bitrix_list_tasks", "List open Bitrix24 tasks, by default the user's own, nearest deadline first.",
                       {"query": _QUERY, "only_mine": {"type": "boolean", "description": "Default true."}}, []),
         _list_tasks, validate=_validator(s.ListTasksArgs)),
    Tool(ID, fn_schema(
        "bitrix_create_lead", "Create a lead in Bitrix24 CRM. The user is asked to approve it first.",
        {"title": _TITLE, "name": {"type": "string", "description": f"Person's full name, up to {s.NAME_MAX} characters."},
         "phone": {"type": "string", "description": "International format, e.g. +998901234567"},
         "email": {"type": "string"}, "comments": _LONG,
         "opportunity": {**_AMOUNT, "description": "Expected amount, 0 or more."}}, ["title"]),
        _create_lead, validate=_validator(s.CreateLeadArgs), gated=True,
        summarize=_summary("Create a Bitrix24 lead", ("title", "name", "phone", "email", "opportunity", "comments"))),
    Tool(ID, fn_schema(
        "bitrix_create_deal", "Create a deal in Bitrix24 CRM. The user is asked to approve it first.",
        {"title": _TITLE, "opportunity": _AMOUNT, "currency": _CURRENCY, "stage_id": _STAGE,
         "contact_id": _ID, "company_id": _ID, "comments": _LONG}, ["title"]),
        _create_deal, validate=_validator(s.CreateDealArgs), gated=True,
        summarize=_summary("Create a Bitrix24 deal", ("title", "opportunity", "currency", "stage_id", "contact_id", "company_id", "comments"))),
    Tool(ID, fn_schema(
        "bitrix_update_deal",
        "Change a Bitrix24 deal: move it to another stage, change the amount, title or comments. Approval required.",
        {"deal_id": _ID, "stage_id": {**_STAGE, "description": "Target stage id from bitrix_deal_stages."},
         "title": _TITLE, "opportunity": _AMOUNT, "currency": _CURRENCY, "comments": _LONG}, ["deal_id"]),
        _update_deal, validate=_validator(s.UpdateDealArgs), gated=True,
        summarize=_summary("Update a Bitrix24 deal", ("deal_id", "stage_id", "title", "opportunity", "currency", "comments"))),
    Tool(ID, fn_schema(
        "bitrix_add_comment",
        "Add a comment to the timeline of a Bitrix24 deal, lead, contact or company. Approval required.",
        {"entity": {"type": "string", "enum": ["deal", "lead", "contact", "company"]},
         "entity_id": _ID, "text": _LONG}, ["entity", "entity_id", "text"]),
        _add_comment, validate=_validator(s.AddCommentArgs), gated=True,
        summarize=_summary("Add a comment in Bitrix24", ("entity", "entity_id", "text"))),
    Tool(ID, fn_schema(
        "bitrix_create_task", "Create a Bitrix24 task for the user. Approval required.",
        {"title": _TITLE, "description": _LONG,
         "deadline": {"type": "string", "description": "ISO 8601 date-time, e.g. 2026-11-25T18:00:00+05:00"}}, ["title"]),
        _create_task, validate=_validator(s.CreateTaskArgs), gated=True,
        summarize=_summary("Create a Bitrix24 task", ("title", "deadline", "description"))),
]
