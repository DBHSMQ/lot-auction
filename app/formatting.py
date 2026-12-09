from datetime import datetime, timezone
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def format_money(value: int) -> str:
    return f"{value:,}".replace(",", " ") + " ₽"


def _byte_amount(amount: float) -> str:
    if abs(amount - round(amount)) < 0.05:
        return str(int(round(amount)))
    return f"{amount:.1f}"


def format_bytes(size: int) -> str:
    value = max(0, int(size))
    if value < 1024:
        return f"{value} Б"
    if value < 1024 * 1024:
        return f"{_byte_amount(value / 1024)} КБ"
    mebibytes = value / (1024 * 1024)
    if mebibytes < 10240:
        return f"{_byte_amount(mebibytes)} МБ"
    return f"{_byte_amount(value / (1024 * 1024 * 1024))} ГБ"


def format_bytes_ru(size: int) -> str:
    """Короткий размер для квоты: 1024 МиБ показывается как «1 ГБ», дробь через запятую."""

    value = max(0, int(size))
    if value < 1024:
        return f"{value} Б"
    chosen_step, chosen_unit = 1024, "КБ"
    for step, unit in ((1024, "КБ"), (1024**2, "МБ"), (1024**3, "ГБ")):
        if value < step * 1024 or unit == "ГБ":
            chosen_step, chosen_unit = step, unit
            break
    amount = value / chosen_step
    if abs(amount - round(amount)) < 0.05:
        text = str(int(round(amount)))
    else:
        text = f"{amount:.1f}".replace(".", ",")
    return f"{text} {chosen_unit}"


def format_dt(value: datetime) -> str:
    return as_utc(value).astimezone(MSK).strftime("%d.%m.%Y %H:%M")


def format_phone(value: object) -> str:
    if not isinstance(value, str) or len(value) != 12 or not value.startswith("+7") or not value[2:].isdigit():
        return "" if value is None else str(value)
    digits = value[2:]
    return f"+7 {digits[:3]} {digits[3:6]}-{digits[6:8]}-{digits[8:]}"


def initials(value: object) -> str:
    parts = str(value or "").split()
    if not parts:
        return "?"
    letters = parts[0][:1]
    if len(parts) > 1:
        letters += parts[1][:1]
    return letters.upper()


def isoformat(value: datetime) -> str:
    return as_utc(value).isoformat()


def seconds_left(ends_at: datetime, moment: datetime) -> int:
    delta = as_utc(ends_at) - as_utc(moment)
    return max(0, int(delta.total_seconds()))


def bids_label(count: int) -> str:
    n = abs(count) % 100
    n1 = n % 10
    if 11 <= n <= 14:
        word = "ставок"
    elif n1 == 1:
        word = "ставка"
    elif 2 <= n1 <= 4:
        word = "ставки"
    else:
        word = "ставок"
    return f"{count} {word}"


def format_remaining(seconds: int) -> str:
    if seconds <= 0:
        return "Завершён"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        return f"{days} д {hours} ч"
    if hours > 0:
        return f"{hours} ч {minutes} мин"
    if minutes > 0:
        return f"{minutes} мин {secs} с"
    return f"{secs} с"
