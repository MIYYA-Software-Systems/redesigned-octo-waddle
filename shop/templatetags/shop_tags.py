from django import template

from shop.human import dollars

register = template.Library()


@register.filter
def money(cents):
    return dollars(cents)
