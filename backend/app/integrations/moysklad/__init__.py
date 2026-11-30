"""МойСклад: stock, customer orders, counterparties and sales reports over JSON API 1.2 (user access token)."""

from app.integrations.base import Integration
from app.integrations.moysklad import client
from app.integrations.moysklad.router import router
from app.integrations.moysklad.tools import TOOLS

integration = Integration(
    id=client.ID,
    title=client.TITLE,
    is_connected=client.is_connected,
    account_summary=client.account_summary,
    router=router,
    tools=TOOLS,
    prompt_scope="their МойСклад (MoySklad) inventory: stock, customer orders, counterparties, sales",
    prompt_actions="create customer orders and counterparties in МойСклад",
    prompt_hint="For МойСклад, use moysklad_stock for stock levels and product ids, moysklad_list_orders / "
    "moysklad_get_order for orders, moysklad_sales_report or moysklad_dashboard for sales figures. "
    "Before creating an order, find the customer with moysklad_search_counterparties and the products with "
    "moysklad_stock. Amounts are in the account currency; link documents with their `url`.",
    prompt_approval="creating anything in МойСклад",
)
