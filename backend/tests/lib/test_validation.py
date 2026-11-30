"""Shared validation helpers (app/lib/validation.py) and the tool-argument entry points in
app/integrations/base.py."""

from datetime import date, datetime
from functools import partial
from typing import Annotated

import pytest
from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.base import make_tool_validator, validate_tool_args
from app.integrations.errors import IntegrationError
from app.lib import validation as v
from app.lib.errors import FIELD_MESSAGES


def err(fn, *args, **kwargs) -> PydanticCustomError:
    with pytest.raises(PydanticCustomError) as e:
        fn(*args, **kwargs)
    return e.value


# ----------------------------------------------------------------------------- field_error


def test_field_error_default_message_and_field():
    e = v.field_error("too_long")
    assert (e.type, e.message(), e.context) == ("too_long", FIELD_MESSAGES["too_long"], None)
    e = v.field_error("too_long", "At most 3", field="title")
    assert (e.message(), e.context) == ("At most 3", {"field": "title"})
    assert v.field_error("no_such_code").message() == "no_such_code"


# ----------------------------------------------------------------------------- text


def test_require_str():
    assert v.require_str(" a ") == " a "
    assert err(v.require_str, None).type == "required"
    assert err(v.require_str, 5).type == "invalid"


@pytest.mark.parametrize("value, multiline, bad", [
    ("a\x00b", False, True), ("a\x7fb", False, True), ("a\nb", False, True), ("a\tb", False, True),
    ("a\nb", True, False), ("a\tb\r\n", True, False), ("a\x0bb", True, True), ("a\x1bb", True, True),
])
def test_control_patterns(value, multiline, bad):
    pattern = v.CONTROL_CHARS_MULTILINE_RE if multiline else v.CONTROL_CHARS_RE
    assert bool(pattern.search(value)) is bad


def test_has_unicode_control():
    assert v.has_unicode_control("a\x85b")  # C1, not in the ASCII pattern
    assert not v.has_unicode_control("a​b")  # zero-width space is Cf
    assert v.has_unicode_control("a​b", categories=("Cc", "Cf"))
    assert v.has_unicode_control("a\nb")
    assert not v.has_unicode_control("a\nb", allow="\n")


def test_clean_text_basics():
    assert v.clean_text("  hi  ", 10) == "hi"
    assert v.clean_text(None, 10) is None
    assert v.clean_text("   ", 10) is None
    assert err(v.clean_text, None, 10, required=True).type == "required"
    assert err(v.clean_text, "  ", 10, required=True).type == "required"
    e = err(v.clean_text, "abcd", 3)
    assert (e.type, e.message()) == ("too_long", "At most 3 characters")
    assert v.clean_text("abc", 3) == "abc"


def test_clean_text_control_chars_checked_after_strip():
    assert v.clean_text("line\n", 10) == "line"  # trailing newline is stripped, not refused
    assert err(v.clean_text, "a\nb", 10).type == "control_chars"
    assert v.clean_text("a\nb", 10, multiline=True) == "a\nb"
    assert err(v.clean_text, "a\x00b", 10, multiline=True).type == "control_chars"


def test_clean_text_types():
    e = err(v.clean_text, 5, 10)
    assert (e.type, e.message()) == ("invalid", "Must be a string")
    assert v.clean_text(5, 10, numbers=True) == "5"
    assert v.clean_text(2.5, 10, numbers=True) == "2.5"
    e = err(v.clean_text, True, 10, numbers=True, type_message=None)
    assert (e.type, e.message()) == ("invalid", FIELD_MESSAGES["invalid"])
    assert err(v.clean_text, ["a"], 10, numbers=True).type == "invalid"


# ----------------------------------------------------------------------------- formats


def test_check_email():
    assert v.check_email("Bob@Example.COM") == "Bob@Example.COM"
    assert v.check_email("Bob@Example.COM", normalize=True) == "Bob@example.com"
    assert err(v.check_email, "bad@").type == "invalid_email"
    assert err(v.check_email, "a b@x.com").type == "invalid_email"


def test_phone_digits():
    assert v.phone_digits("+998 (90) 123-45-67", min_digits=5, max_digits=15) == "998901234567"
    assert v.phone_digits("12.34.5", min_digits=5, max_digits=15) == "12345"
    assert err(v.phone_digits, "1234", min_digits=5, max_digits=15).type == "invalid_phone"
    assert err(v.phone_digits, "1" * 16, min_digits=5, max_digits=15).type == "invalid_phone"
    assert err(v.phone_digits, "998x901234567", min_digits=5, max_digits=15).type == "invalid_phone"
    assert err(v.phone_digits, "99+8901234567", min_digits=5, max_digits=15).type == "invalid_phone"


def test_normalize_uuid():
    u = "0CBFC512-618E-FA7D-5FA3-06250BCA064C"
    assert v.normalize_uuid(f" {u} ", "x_invalid_id") == u.lower()
    for bad in (None, 5, "", "zzzzzzzz-618e-fa7d-5fa3-06250bca064c", u.replace("-", ""), u + "\nx"):
        assert err(v.normalize_uuid, bad, "x_invalid_id").type == "x_invalid_id"


def test_numeric_id_re():
    r = v.numeric_id_re(3)
    assert all(r.match(s) for s in ("1", "10", "999"))
    assert not any(r.match(s) for s in ("0", "01", "1000", "-1", "1a", "../1", ""))


# ----------------------------------------------------------------------------- numbers


@pytest.mark.parametrize("value, expected", [(5, 5), (5.0, 5), ("5", 5), (" 7 ", 7), ("-0", 0), (100, 100)])
def test_check_int_accepts(value, expected):
    assert v.check_int(value, 0, 100) == expected


@pytest.mark.parametrize("value", [True, False, 5.5, "5.0", "x", "", None, "1234567890", [], float("inf")])
def test_check_int_invalid(value):
    assert err(v.check_int, value, 0, 100).type == "invalid"


def test_check_int_default_range_and_messages():
    assert v.check_int(None, 1, 10, default=3) == 3
    assert v.check_int("", 1, 10, default=None) is None
    e = err(v.check_int, 11, 1, 10, range_message="Page must be 1 to 10")
    assert (e.type, e.message()) == ("out_of_range", "Page must be 1 to 10")
    assert err(v.check_int, 0, 1, 10).message() == FIELD_MESSAGES["out_of_range"]
    assert err(v.check_int, "x", 1, 10, invalid_message="Must be a whole number").message() == "Must be a whole number"
    check = v.int_in(1, 10, default=2)
    assert (check(None), check("4")) == (2, 4)


def test_parse_number():
    assert v.parse_number(3) == 3.0 and isinstance(v.parse_number(3), float)
    assert v.parse_number(" 2.5 ") == 2.5
    assert err(v.parse_number, "2,5").type == "invalid"
    assert v.parse_number("2,5", decimal_comma=True) == 2.5
    for bad in (True, None, [], {}, "x", "1,2,3"):
        e = err(v.parse_number, bad, decimal_comma=True, invalid_message="Must be a number")
        assert (e.type, e.message()) == ("invalid", "Must be a number")
    assert err(v.parse_number, "inf", invalid_message="Must be a number").message() == "Must be a number"
    e = err(v.parse_number, "nan", invalid_message="Must be a number", nonfinite_message="Must be a finite number")
    assert e.message() == "Must be a finite number"
    assert err(v.parse_number, 10**400).type == "invalid"  # too big for a float: refused, not a crash


# ----------------------------------------------------------------------------- dates


def test_parse_iso_day():
    assert v.parse_iso_day("2026-11-30") == date(2026, 11, 30)
    assert v.parse_iso_day("2026-11-30T23:59:00+05:00") == date(2026, 11, 30)
    assert v.parse_iso_day("2026-11-30T10:00Z") == date(2026, 11, 30)
    for bad in ("2026-13-01", "30.11.2026", "2026-11-30T25:00"):
        with pytest.raises(ValueError):
            v.parse_iso_day(bad)


def test_check_date_order():
    v.check_date_order(date(2026, 1, 1), date(2026, 1, 1), "x_order")
    v.check_date_order(None, date(2026, 1, 1), "x_order")
    v.check_date_order("2026-01-01", "2026-01-02", "x_order")
    e = err(v.check_date_order, date(2026, 1, 2), date(2026, 1, 1), "x_order", field="end_date")
    assert (e.type, e.context) == ("x_order", {"field": "end_date"})
    e = err(v.check_date_order, "2026-02-01", "2026-01-01", "invalid_date", message="from is after to")
    assert e.message() == "from is after to"


def test_check_max_span():
    d = date(2026, 1, 1)
    v.check_max_span(d, date(2026, 1, 11), 10, "x_long")  # end - start = 10 days
    assert err(v.check_max_span, d, date(2026, 1, 12), 10, "x_long").type == "x_long"
    # both ends counted: 1st…10th is 10 days, 1st…11th is 11
    v.check_max_span(d, date(2026, 1, 10), 10, "x_long", inclusive=True)
    e = err(v.check_max_span, d, date(2026, 1, 11), 10, "x_long", inclusive=True, field="end_date")
    assert e.context == {"field": "end_date"}
    # datetimes, a missing end and a reversed range are not this check's business
    v.check_max_span(datetime(2026, 1, 1), datetime(2026, 1, 11), 10, "x_long")
    assert err(v.check_max_span, datetime(2026, 1, 1), datetime(2026, 1, 11, 0, 1), 10, "x_long")
    v.check_max_span(d, None, 1, "x_long")
    v.check_max_span(date(2027, 1, 1), d, 1, "x_long")


# ----------------------------------------------------------------------------- errors as text


class Item(BaseModel):
    price: Annotated[float, BeforeValidator(lambda x: v.parse_number(x))]


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, BeforeValidator(lambda x: v.clean_text(x, 5, required=True))]
    items: list[Item] = []
    start: str | None = None
    end: str | None = None

    @model_validator(mode="after")
    def _range(self):
        v.check_date_order(self.start, self.end, "bad_range", field="end")
        return self


def errors_of(data: dict) -> list[dict]:
    with pytest.raises(ValidationError) as e:
        Order.model_validate(data)
    return e.value.errors()


def test_error_loc_styles():
    [e] = errors_of({"title": "ok", "items": [{"price": "x"}]})
    assert v.error_loc(e) == "items.0.price"
    assert v.error_loc(e, style="indexed") == "items[0].price"
    assert v.error_loc(e, style="first") == "items"
    assert v.error_loc(e, strings_only=True) == "items.price"


def test_error_field_ctx_modes():
    [e] = errors_of({"title": "ok", "start": "b", "end": "a"})
    assert v.error_loc(e) == ""
    assert v.error_field(e) == "end"
    assert v.error_field(e, ctx="fallback") == "end"
    assert v.error_field(e, ctx="never") == "arguments"
    assert v.error_field(e, ctx="never", default="") == ""
    [e] = errors_of({"title": "ok", "items": [{"price": "x"}]})
    assert v.error_field(e, style="dotted", ctx="fallback") == "items.0.price"


def test_error_message_options():
    errs = {e["type"]: e for e in errors_of({"title": "too long", "zz": 1})}
    errs |= {e["type"]: e for e in errors_of({})}
    assert v.error_message(errs["missing"]) == "Field required"
    assert v.error_message(errs["missing"], missing="required") == "required"
    assert v.error_message(errs["extra_forbidden"], extra="unknown argument") == "unknown argument"
    assert v.error_message(errs["too_long"]) == "At most 5 characters"
    assert v.error_message(errs["too_long"], code_first=True) == FIELD_MESSAGES["too_long"]
    assert v.error_message({"type": "x"}) == "invalid value"
    assert v.error_message({"type": "x"}, fallback=None) == "x"


def test_describe_errors():
    with pytest.raises(ValidationError) as e:
        Order.model_validate({"title": "too long", "zz": "secret-value", "items": [{"price": "x"}, {"price": "y"}]})
    text = v.describe_errors(e.value, message=partial(v.error_message, extra="unknown argument"))
    assert text == ("title: At most 5 characters; items: Invalid value; items: Invalid value; zz: unknown argument")
    assert "secret-value" not in text
    assert v.describe_errors(e.value, field=v.error_loc, limit=2) == (
        "title: At most 5 characters; items.0.price: Invalid value")
    assert v.describe_errors(e.value, dedupe=True, limit=3).count("items: Invalid value") == 1
    # an empty field name gives the bare message
    assert v.describe_errors(e.value, field=lambda _e: "", limit=1) == "At most 5 characters"


# ----------------------------------------------------------------------------- base: tool arguments


class Args(BaseModel):
    query: Annotated[str | None, BeforeValidator(lambda x: v.clean_text(x, 5))] = None
    page: Annotated[int, BeforeValidator(v.int_in(1, 9, default=1))] = 1
    chat: str | None = None


describe = partial(v.describe_errors, field=v.error_field)


def test_validate_tool_args_ok_and_error():
    assert validate_tool_args(Args, {"query": " hi ", "page": "2"}, integration_id="demo", describe=describe).page == 2
    with pytest.raises(IntegrationError) as e:
        validate_tool_args(Args, {"query": "toolong", "page": 0}, integration_id="demo", describe=describe,
                           prefix="Invalid arguments: ")
    assert (e.value.status_code, e.value.code) == (400, "demo_invalid_request")
    assert str(e.value) == ("Invalid arguments: query: At most 5 characters; "
                            "page: This value is out of range")


def test_validate_tool_args_not_an_object():
    kw = {"integration_id": "demo", "describe": describe}
    assert validate_tool_args(Args, None, **kw).page == 1  # coerced to {}
    assert validate_tool_args(Args, [1], **kw).page == 1
    with pytest.raises(IntegrationError, match="must be an object"):
        validate_tool_args(Args, None, not_object="must be an object", **kw)
    assert validate_tool_args(Args, None, not_object="must be an object", none_is_empty=True, **kw).page == 1
    with pytest.raises(IntegrationError, match="must be an object"):
        validate_tool_args(Args, [1], not_object="must be an object", none_is_empty=True, **kw)
    with pytest.raises(IntegrationError, match="valid dictionary"):  # handed to the model as is
        validate_tool_args(Args, [1], coerce_not_object=False, **kw)


def test_validate_tool_args_required_keys():
    kw = {"integration_id": "demo", "describe": describe, "required": ("chat",)}
    with pytest.raises(KeyError, match="chat"):
        validate_tool_args(Args, {"chat": None}, **kw)
    assert validate_tool_args(Args, {"chat": "me"}, **kw).chat == "me"


def test_make_tool_validator():
    def parse(model, args, required=()):
        return validate_tool_args(model, args, integration_id="demo", describe=describe, required=required)

    validator = make_tool_validator(parse, exclude_none=True)
    assert validator(Args)({"query": " a "}) == {"query": "a", "page": 1}
    with pytest.raises(KeyError):
        validator(Args, ("chat",))({})
    assert make_tool_validator(parse)(Args)({}) == {"query": None, "page": 1, "chat": None}
