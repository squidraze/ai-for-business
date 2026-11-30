"""Registry of all integrations. Adding one = a new package + one line here."""

from app.integrations.base import Integration
from app.integrations.billz import integration as billz
from app.integrations.bitrix24 import integration as bitrix24
from app.integrations.eskiz import integration as eskiz
from app.integrations.gmail import integration as gmail
from app.integrations.google_sheets import integration as google_sheets
from app.integrations.moysklad import integration as moysklad
from app.integrations.retailcrm import integration as retailcrm
from app.integrations.telegram import integration as telegram
from app.integrations.telegram_bot import integration as telegram_bot

INTEGRATIONS: list[Integration] = [
    telegram_bot,
    telegram,
    gmail,
    google_sheets,
    bitrix24,
    retailcrm,
    billz,
    moysklad,
    eskiz,
]
