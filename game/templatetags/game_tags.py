import json
from urllib.parse import urlencode

from django import template
from django.utils.safestring import mark_safe

from ..money import NBSP, fmt_money

register = template.Library()


@register.filter
def rub(kopecks):
    return fmt_money(kopecks)


@register.filter
def rub_signed(kopecks):
    return fmt_money(kopecks, sign=True)


@register.filter
def rub_plain(kopecks):
    """Рубли числом для полей ввода: 12345 → «123.45», 1200 → «12»."""
    if kopecks is None:
        return ""
    rub_, kop = divmod(int(kopecks), 100)
    return f"{rub_}.{kop:02d}" if kop else str(rub_)


@register.filter
def num(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        value = round(value, 1)
        text = f"{value:,.1f}".replace(",", NBSP).replace(".", ",")
        return text[:-2] if text.endswith(",0") else text
    return f"{int(value):,}".replace(",", NBSP)


@register.filter
def pct(value, digits=0):
    if value is None:
        return "—"
    return f"{value * 100:.{int(digits)}f}".replace(".", ",") + NBSP + "%"


@register.filter
def sign_class(value):
    if value is None or value == 0:
        return "zero"
    return "pos" if value > 0 else "neg"


@register.filter
def absval(value):
    return abs(value) if value is not None else None


@register.filter
def get(mapping, key):
    if mapping is None:
        return None
    return mapping.get(key)


@register.filter
def times(value, arg):
    return value * arg


@register.filter
def percent_of(value, total):
    if not total:
        return 0
    return max(0, min(100, round(100 * value / total)))


@register.filter
def to_json(value):
    return mark_safe(json.dumps(value, ensure_ascii=False))


@register.simple_tag(takes_context=True)
def qs(context, **kwargs):
    """Текущая строка запроса с заменой параметров: {% qs page=2 %}."""
    params = context["request"].GET.copy()
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + urlencode(params, doseq=True)


@register.simple_tag
def bar_chart(series, key, height=90):
    """Столбчатая диаграмма по дням (SVG рисуется на сервере, без JS-библиотек).
    Положительные значения — зелёные вверх, отрицательные — красные вниз."""
    values = [row[key] for row in series]
    if not values:
        return ""
    top = max(max(values), 0)
    bottom = min(min(values), 0)
    span = (top - bottom) or 1
    width = 100.0
    bar = width / len(values)
    zero_y = height * top / span
    parts = [
        f'<svg class="bars" viewBox="0 0 {width:.0f} {height}" preserveAspectRatio="none" role="img" '
        f'aria-label="Диаграмма по дням">',
        f'<line x1="0" x2="{width:.0f}" y1="{zero_y:.2f}" y2="{zero_y:.2f}" class="bars-zero"/>',
    ]
    for i, (row, value) in enumerate(zip(series, values)):
        h = abs(value) * height / span
        y = zero_y - h if value >= 0 else zero_y
        cls = "bar-pos" if value >= 0 else "bar-neg"
        title = f"День {row['day']}: {fmt_money(value, sign=True)}"
        parts.append(
            f'<rect class="{cls}" x="{i * bar + bar * 0.12:.3f}" y="{y:.2f}" width="{bar * 0.76:.3f}" '
            f'height="{max(h, 0.6):.2f}"><title>{title}</title></rect>'
        )
    parts.append("</svg>")
    legend = (
        f'<div class="bars-legend"><span>день {series[0]["day"]}</span>'
        f'<span>макс. {fmt_money(max(values), sign=True)} · мин. {fmt_money(min(values), sign=True)}</span>'
        f'<span>день {series[-1]["day"]}</span></div>'
    )
    return mark_safe("".join(parts) + legend)
