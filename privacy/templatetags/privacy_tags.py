from django import template

from privacy.models import Policy

register = template.Library()


@register.simple_tag
def policy_published():
    """Maxfiylik havolasi faqat matn nashr qilingandan keyin chiqadi."""
    return Policy.objects.filter(published_at__isnull=False).exists()
