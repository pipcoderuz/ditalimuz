from django import template

from ops.emails import needs_confirming

register = template.Library()


@register.simple_tag(takes_context=True)
def email_to_confirm(context):
    """Tasdiqlanmagan email yoki bo'sh matn (tasdiqlangan, email yo'q yoki pochta sozlanmagan)."""
    user = context["request"].user
    return user.email if needs_confirming(user) else ""
