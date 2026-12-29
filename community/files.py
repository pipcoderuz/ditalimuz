"""Himoyalangan fayllar: chatga va javoblarga biriktirilganlar. Kim ocha olishini chaqiruvchi tekshiradi."""
from django.http import FileResponse, Http404


def private_file(attachment):
    """Rasm sahifada ko'rinadi, qolgan hammasi faqat yuklab olinadi (yuborilgan HTML sayt nomidan ochilmasin)."""
    try:
        stream = attachment.file.open("rb")
    except OSError as exc:
        raise Http404 from exc
    kind = attachment.image_type
    response = FileResponse(stream, as_attachment=not kind, filename=attachment.name, content_type=kind or "application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    return response
