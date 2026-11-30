"""BILLZ retail POS / inventory: shops, products with stock, customers, sales reports, debts."""

from app.integrations.base import Integration
from app.integrations.billz import client
from app.integrations.billz.router import router
from app.integrations.billz.tools import TOOLS

integration = Integration(
    id=client.ID,
    title=client.TITLE,
    is_connected=client.is_connected,
    account_summary=client.account_summary,
    router=router,
    tools=TOOLS,
    prompt_scope="their BILLZ store system (shops, products with stock and prices, customers, sales, debts)",
    prompt_actions="add customers to BILLZ",
    prompt_hint="For BILLZ: sales per shop for a period → billz_sales_by_shop; money and payment types → "
    "billz_sales_totals; best sellers → billz_product_sales; running out → billz_low_stock; stock or price of "
    "an item → billz_search_products; who owes → billz_list_debts. Dates are YYYY-MM-DD in Tashkent time. "
    "A 'no permission' error means the user must enable that section for the integration key's role in BILLZ.",
    prompt_approval="adding a customer to BILLZ",
)
