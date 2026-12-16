"""Форматирование и разбор денег. Внутри всегда целые копейки."""

from decimal import Decimal, InvalidOperation

NBSP = " "


def fmt_money(kopecks: int | None, sign: bool = False) -> str:
    """12345678 → «123 456,78 ₽»; целые рубли без копеек: «1 200 ₽»."""
    if kopecks is None:
        return "—"
    kopecks = int(kopecks)
    negative = kopecks < 0
    rub, kop = divmod(abs(kopecks), 100)
    text = f"{rub:,}".replace(",", NBSP)
    if kop:
        text += f",{kop:02d}"
    prefix = "−" if negative else ("+" if sign and kopecks > 0 else "")
    return f"{prefix}{text}{NBSP}₽"


def parse_rub(value: str) -> int:
    """«1 234,5» → 123450 копеек. Бросает ValueError на мусор и дробные копейки."""
    cleaned = str(value).replace(NBSP, "").replace(" ", "").replace("₽", "").replace(",", ".").strip()
    if not cleaned:
        raise ValueError("пустая сумма")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"не похоже на сумму: {value!r}") from exc
    kopecks = amount * 100
    if kopecks != kopecks.to_integral_value():
        raise ValueError("сумма точнее копейки")
    return int(kopecks)
