"""Phone normalisation, recipient lists and SMS text checks (pure functions, no HTTP)."""

import pytest

from app.integrations.errors import IntegrationError
from app.integrations.eskiz import client as eskiz

N = "998901234567"


@pytest.mark.parametrize(
    "raw",
    [
        "+998 90 123 45 67",
        "+998901234567",
        "998901234567",
        "998 90 123 45 67",
        "901234567",
        "90 123 45 67",
        "90-123-45-67",
        "(90) 123-45-67",
        "+998 (90) 123-45-67",
        "+998-90-123-45-67",
        "00998901234567",
        "00 998 90 123 45 67",
        "  +998 90 123 45 67  ",
        "998.90.123.45.67",
        998901234567,
        901234567,
    ],
)
def test_normalize_phone_accepts_uzbek_forms(raw):
    assert eskiz.normalize_phone(raw) == N


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("+998 33 765 43 21", "998337654321"),
        ("+998 99 000 00 00", "998990000000"),
        ("77 111 22 33", "998771112233"),
    ],
)
def test_normalize_phone_other_operators(raw, expected):
    assert eskiz.normalize_phone(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        None,
        "   ",
        "12345",  # too short
        "90123456",  # 8 digits
        "9012345678",  # 10 digits
        "99890123456",  # 11 digits
        "9989012345678",  # 13 digits
        "998901234567890",  # too long
        "+7 901 234 56 78",  # Russia
        "+1 415 555 0100",  # USA
        "+44 20 7946 0958",  # UK
        "+996 555 123 456",  # Kyrgyzstan, 12 digits but not 998
        "+44 1234567",  # 9 digits after a foreign '+' code must not become 998...
        "+(44) 123-45-67",
        "0998901234567",  # one leading zero only
        "000998901234567",
        "+00998901234567",
        "+998 90 ABC 45 67",  # letters: the 9 digits left over must not be guessed into a number
        "99890123456a7",
        "90 123 45 67 ext",
        "phone",
        "abc901234567",
        "998901234567@",
    ],
)
def test_normalize_phone_rejects(raw):
    with pytest.raises(IntegrationError) as e:
        eskiz.normalize_phone(raw)
    assert e.value.code == "eskiz_invalid_phone"
    assert e.value.status_code == 400


def test_normalize_phones_dedupes_keeping_order():
    out = eskiz.normalize_phones(["+998 90 123 45 67", "998337654321", "901234567", "00998901234567", "33 765 43 21"])
    assert out == [N, "998337654321"]


def test_normalize_phones_splits_a_string():
    assert eskiz.normalize_phones("+998901234567, 998337654321;\n 99 000 00 00") == [
        N,
        "998337654321",
        "998990000000",
    ]


def test_normalize_phones_skips_blank_entries():
    assert eskiz.normalize_phones(["", "  ", None, N]) == [N]


def test_normalize_phones_reports_bad_numbers():
    with pytest.raises(IntegrationError) as e:
        eskiz.normalize_phones([N, "12345", "+7 901 234 56 78"])
    assert e.value.code == "eskiz_invalid_phone"
    assert "12345" in e.value.message and "+7 901 234 56 78" in e.value.message


@pytest.mark.parametrize("raw", [[], ["", None], "", " , ;"])
def test_normalize_phones_empty(raw):
    with pytest.raises(IntegrationError) as e:
        eskiz.normalize_phones(raw)
    assert e.value.code == "eskiz_invalid_request"


@pytest.mark.parametrize("raw", [None, 998901234567, {"to": N}, (N,)])
def test_normalize_phones_not_a_list(raw):
    with pytest.raises(IntegrationError) as e:
        eskiz.normalize_phones(raw)
    assert e.value.code == "eskiz_invalid_request"


def _numbers(n: int) -> list[str]:
    return [f"99890{i:07d}" for i in range(n)]


def test_batch_cap_exactly_100_is_fine():
    assert len(eskiz.normalize_phones(_numbers(100))) == 100


def test_batch_cap_101_is_refused():
    with pytest.raises(IntegrationError) as e:
        eskiz.normalize_phones(_numbers(101))
    assert e.value.code == "eskiz_too_many_recipients"
    assert e.value.status_code == 400


def test_batch_cap_counts_after_dedup():
    # 150 entries, but only 100 distinct numbers (each written twice in different forms)
    numbers = _numbers(100)
    raw = numbers + ["+" + n for n in numbers[:50]]
    assert len(eskiz.normalize_phones(raw)) == 100


@pytest.mark.parametrize("text", ["", "   ", None, "\n\t"])
def test_check_text_empty(text):
    with pytest.raises(IntegrationError) as e:
        eskiz.check_text(text)
    assert e.value.code == "eskiz_empty_message"
    assert e.value.status_code == 400


def test_check_text_too_long():
    with pytest.raises(IntegrationError) as e:
        eskiz.check_text("я" * (eskiz.MAX_TEXT + 1))
    assert e.value.code == "eskiz_message_too_long"


def test_check_text_limit_and_strip():
    assert eskiz.check_text("я" * eskiz.MAX_TEXT) == "я" * eskiz.MAX_TEXT
    assert eskiz.check_text("  Salom!  ") == "Salom!"


def test_error_messages_registered():
    from app.lib.errors import MESSAGES

    for code in (
        "eskiz_not_connected",
        "eskiz_unavailable",
        "eskiz_rate_limited",
        "eskiz_invalid_credentials",
        "eskiz_invalid_phone",
        "eskiz_too_many_recipients",
        "eskiz_empty_message",
        "eskiz_message_too_long",
        "eskiz_send_failed",
    ):
        assert MESSAGES.get(code)


@pytest.mark.parametrize(
    "days, start, end, expected",
    [
        (None, "2026-11-01", "2026-11-07", ("2026-11-01 00:00", "2026-11-07 23:59")),
        (None, "2026-11-01 08:30", "2026-11-01 18:15", ("2026-11-01 08:30", "2026-11-01 18:15")),
        (None, "2026-11-01T08:30", "2026-11-02T09:00", ("2026-11-01 08:30", "2026-11-02 09:00")),
        (5, None, "2026-11-10", ("2026-11-05 23:59", "2026-11-10 23:59")),
    ],
)
def test_period_formats(days, start, end, expected):
    assert eskiz._period(days, start, end) == expected


def test_period_days_are_clamped():
    from datetime import datetime

    f, t = eskiz._period(10_000, None, "2026-11-30")
    span = datetime.strptime(t, "%Y-%m-%d %H:%M") - datetime.strptime(f, "%Y-%m-%d %H:%M")
    assert span.days == 366
    f, t = eskiz._period(0, None, "2026-11-30")  # 0 / None → default 30
    span = datetime.strptime(t, "%Y-%m-%d %H:%M") - datetime.strptime(f, "%Y-%m-%d %H:%M")
    assert span.days == 30


def test_period_swapped_dates_are_refused():
    with pytest.raises(IntegrationError) as e:
        eskiz._period(None, "2026-11-07", "2026-11-01")
    assert e.value.code == "eskiz_invalid_request"


def test_period_bad_date():
    with pytest.raises(IntegrationError) as e:
        eskiz._period(None, "yesterday", None)
    assert e.value.code == "eskiz_invalid_request"


def test_message_view_cost_is_price_times_parts():
    v = eskiz._message_view({"id": 7, "to": 998901234567, "message": "Hi", "price": "50", "parts_count": 3})
    assert v["cost"] == 150.0
    assert v["id"] == "7" and v["to"] == N
    # total_price from Eskiz wins when present
    assert eskiz._message_view({"price": 50, "parts_count": 3, "total_price": "140"})["cost"] == 140.0
    # nothing to compute from
    assert eskiz._message_view({"price": None, "parts_count": 2})["cost"] is None
    assert eskiz._message_view({})["id"] == ""
