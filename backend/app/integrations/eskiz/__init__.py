"""Eskiz.uz SMS gateway: balance, sent-SMS history, sender names, templates; sending with approval."""

from app.integrations.base import Integration
from app.integrations.eskiz import client
from app.integrations.eskiz.router import router
from app.integrations.eskiz.tools import TOOLS

integration = Integration(
    id=client.ID,
    title=client.TITLE,
    is_connected=client.is_connected,
    account_summary=client.account_summary,
    router=router,
    tools=TOOLS,
    prompt_scope="their Eskiz SMS account (balance, sent SMS and delivery statuses, sender names, templates)",
    prompt_actions="send SMS to Uzbek mobile numbers through Eskiz",
    prompt_hint=(
        "For SMS use eskiz_send_sms (one number) or eskiz_send_batch (up to 100 numbers, same text); numbers are "
        "Uzbek mobiles, 998XXXXXXXXX. Eskiz delivers only texts that match a template approved by its moderation "
        "(see eskiz_templates), and an account still in test mode can send only the fixed texts "
        "'Это тест от Eskiz' / 'Bu Eskiz dan test' / 'This is test from Eskiz' - say so if a send is refused. "
        "Check eskiz_balance before a large batch."
    ),
    prompt_approval="sending any SMS through Eskiz",
)
