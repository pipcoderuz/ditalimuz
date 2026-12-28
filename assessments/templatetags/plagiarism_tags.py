from django import template

from assessments.plagiarism import notes_for

register = template.Library()


@register.inclusion_tag("assessments/_plagiarism_note.html")
def plagiarism_note(work):
    """{% plagiarism_note work %} — ish (Submission yoki OpenAnswer) boshqalarnikiga o'xshasa, ogohlantirish. Faqat o'qituvchi sahifalarida."""
    return {"notes": notes_for(work) if work else []}
