from django import template

from assessments import display

register = template.Library()


@register.inclusion_tag("assessments/_answer_view.html")
def answer_view(question, answer=None):
    """{% answer_view q %} — savolning to'g'ri javobi (o'qituvchiga). {% answer_view q a.selected_ids %} — talabaning javobi bilan."""
    return display.review(question, answer)
