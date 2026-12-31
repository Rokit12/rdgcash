from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def rate(value):
    """Exchange rate without trailing zeros: 129.20000000 -> 129.2"""
    d = Decimal(value).quantize(Decimal("0.000001"))
    s = f"{d:f}"
    return s.rstrip("0").rstrip(".") if "." in s else s
