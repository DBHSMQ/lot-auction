import re

from app import texts
from app.constants import (
    BID_MAX,
    BID_MIN,
    CATEGORY_NAME_MAX,
    CATEGORY_NAME_MIN,
    CITY_MAX,
    CITY_MIN,
    DESCRIPTION_MAX,
    DESCRIPTION_MIN,
    DIGIT_STRING_MAX,
    DURATION_MAX_HOURS,
    DURATION_MIN_HOURS,
    EMAIL_MAX,
    EMAIL_MIN,
    NAME_MAX,
    NAME_MIN,
    PASSWORD_MAX,
    PASSWORD_MIN,
    PRICE_MAX,
    PRICE_MIN,
    SEARCH_MAX,
    STEP_MAX,
    STEP_MIN,
    TITLE_MAX,
    TITLE_MIN,
)

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
NAME_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+(?:[ '\-][0-9A-Za-zА-Яа-яЁё]+)*")


def collapse(value: str) -> str:
    return " ".join(value.strip().split())


def parse_int(raw: object) -> tuple[int | None, str | None]:
    if isinstance(raw, bool) or raw is None:
        return None, texts.INTEGER_REQUIRED
    if isinstance(raw, int):
        if raw < 0:
            return None, texts.INTEGER_REQUIRED
        return raw, None
    if isinstance(raw, float):
        return None, texts.INTEGER_REQUIRED
    text = str(raw).strip()
    if text == "":
        return None, texts.INTEGER_REQUIRED
    if not re.fullmatch(r"[0-9]+", text):
        return None, texts.INTEGER_REQUIRED
    if len(text) > DIGIT_STRING_MAX:
        return None, texts.INTEGER_TOO_BIG
    return int(text), None


def validate_email(raw: object) -> tuple[str | None, str | None]:
    if raw is None:
        return None, texts.EMAIL_INVALID
    email = str(raw).strip().lower()
    if not EMAIL_MIN <= len(email) <= EMAIL_MAX or not EMAIL_RE.fullmatch(email):
        return None, texts.EMAIL_INVALID
    local, _, domain = email.partition("@")
    if not local or local.startswith(".") or local.endswith(".") or ".." in email:
        return None, texts.EMAIL_INVALID
    if any(part == "" or part.startswith("-") or part.endswith("-") for part in domain.split(".")):
        return None, texts.EMAIL_INVALID
    return email, None


def validate_phone(raw: object) -> tuple[str | None, str | None]:
    """Пустое значение очищает телефон. Иначе нормализует в +7 и 10 цифр."""

    if raw is None:
        return None, None
    digits = re.sub(r"\D", "", str(raw))
    if digits == "" and str(raw).strip() == "":
        return None, None
    if len(digits) == 11 and digits[0] in {"7", "8"}:
        digits = digits[1:]
    elif len(digits) == 10:
        pass
    else:
        return None, texts.PHONE_RULES
    if len(digits) != 10:
        return None, texts.PHONE_RULES
    return "+7" + digits, None


def validate_display_name(raw: object) -> tuple[str | None, str | None]:
    if raw is None:
        return None, texts.NAME_RULES
    name = collapse(str(raw))
    if not NAME_MIN <= len(name) <= NAME_MAX or not NAME_RE.fullmatch(name):
        return None, texts.NAME_RULES
    return name, None


def validate_password(raw: object) -> str | None:
    if raw is None:
        return texts.PASSWORD_RULES
    password = str(raw)
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        return texts.PASSWORD_RULES
    if any(char.isspace() for char in password):
        return texts.PASSWORD_RULES
    if not any(char.isalpha() for char in password) or not any(char.isdigit() for char in password):
        return texts.PASSWORD_RULES
    return None


def _plain_text(raw: object, min_len: int, max_len: int, message: str) -> tuple[str | None, str | None]:
    if raw is None:
        return None, message
    text = str(raw).strip()
    if any(ord(char) < 32 and char not in "\n\r\t" for char in text):
        return None, message
    if not min_len <= len(text) <= max_len:
        return None, message
    return text, None


def validate_title(raw: object) -> tuple[str | None, str | None]:
    text, error = _plain_text(raw, TITLE_MIN, TITLE_MAX, texts.TITLE_RULES)
    if text is None:
        return None, error
    if any(ord(char) < 32 for char in text):
        return None, texts.TITLE_RULES
    return text, None


def validate_description(raw: object) -> tuple[str | None, str | None]:
    return _plain_text(raw, DESCRIPTION_MIN, DESCRIPTION_MAX, texts.DESCRIPTION_RULES)


def validate_category_name(raw: object) -> tuple[str | None, str | None]:
    name, error = validate_display_name(raw)
    if error or name is None:
        return None, texts.CATEGORY_NAME_RULES
    if not CATEGORY_NAME_MIN <= len(name) <= CATEGORY_NAME_MAX:
        return None, texts.CATEGORY_NAME_RULES
    return name, None


CITY_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:[ \-][A-Za-zА-Яа-яЁё]+)*")


def validate_city(raw: object) -> tuple[str | None, str | None]:
    if raw is None:
        return None, texts.CITY_RULES
    city = collapse(str(raw))
    if not CITY_MIN <= len(city) <= CITY_MAX or not CITY_RE.fullmatch(city):
        return None, texts.CITY_RULES
    return city, None


def validate_condition(raw: object) -> tuple[str | None, str | None]:
    if raw is None:
        return None, texts.CONDITION_RULES
    condition = str(raw).strip().lower()
    if condition not in {"new", "used"}:
        return None, texts.CONDITION_RULES
    return condition, None


def validate_listing_price(raw: object) -> tuple[int | None, str | None]:
    price, error = parse_int(raw)
    if error or price is None:
        return None, error or texts.INTEGER_REQUIRED
    if not PRICE_MIN <= price <= PRICE_MAX:
        return None, texts.LISTING_PRICE_RULES
    return price, None


def validate_search(raw: object) -> tuple[str, str | None]:
    if raw is None:
        return "", None
    text = collapse(str(raw))
    if len(text) > SEARCH_MAX:
        return "", texts.SEARCH_TOO_LONG
    return text, None


def validate_lot_numbers(
    start_price: int | None,
    bid_step: int | None,
    duration_hours: int | None,
    *,
    need_duration: bool,
) -> dict[str, str]:
    fields: dict[str, str] = {}
    if start_price is None or not PRICE_MIN <= start_price <= PRICE_MAX:
        fields["start_price"] = texts.PRICE_RULES
    if bid_step is None or not STEP_MIN <= bid_step <= STEP_MAX:
        fields["bid_step"] = texts.STEP_RULES
    elif "start_price" not in fields and bid_step > start_price:
        fields["bid_step"] = texts.STEP_GT_PRICE
    if need_duration and (duration_hours is None or not DURATION_MIN_HOURS <= duration_hours <= DURATION_MAX_HOURS):
        fields["duration_hours"] = texts.DURATION_RULES
    return fields


def validate_bid_amount(amount: int | None) -> str | None:
    if amount is None or not BID_MIN <= amount <= BID_MAX:
        return texts.BID_RANGE
    return None
