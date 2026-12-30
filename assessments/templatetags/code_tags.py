from django import template

from assessments import trials

register = template.Library()


@register.inclusion_tag("assessments/_code_try.html")
def code_try(assignment):
    """{% code_try assignment %} — ochiq misollar va «Sinab ko'rish» tugmasi (forma ichida). Sinab bo'lmaydigan topshiriqda hech narsa chiqmaydi."""
    return {"assignment": assignment, "examples": trials.examples(assignment)}
