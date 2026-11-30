"""RetailCRM (API v5) over a user's API key: orders, customers, statuses, products."""

from app.integrations.base import Integration
from app.integrations.retailcrm import client
from app.integrations.retailcrm.router import router
from app.integrations.retailcrm.tools import TOOLS

integration = Integration(
    id=client.ID,
    title=client.TITLE,
    is_connected=client.is_connected,
    account_summary=client.account_summary,
    router=router,
    tools=TOOLS,
    prompt_scope="their RetailCRM (orders, customers, products and stock)",
    prompt_actions="create RetailCRM orders and customers, change order statuses, add customer notes",
    prompt_hint="For RetailCRM, use retailcrm_list_orders / retailcrm_search_customers; to change a status, "
    "get the codes with retailcrm_order_statuses first; for order items, find offer_id with "
    "retailcrm_search_products. Mention amounts with their currency and order numbers, not internal ids.",
    prompt_approval="any change in RetailCRM",
)
