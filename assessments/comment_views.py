"""Baholashdagi tayyor izohlar: saqlash va o'chirish. Javob — yangilangan ro'yxat (HTML bo'lagi), uni assets/src/desk.js almashtiradi."""
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from accounts.permissions import teacher_required
from accounts.richtext import RichTextFormField
from design.texts import tr

from .models import SavedComment


def _list(request):
    return render(request, "assessments/_saved_comments.html", {"saved_comments": request.user.saved_comments.all()})


@teacher_required
@require_POST
def comment_save(request):
    text, mine = RichTextFormField(required=False).clean(request.POST.get("comment", "")), request.user.saved_comments
    if not text:
        return JsonResponse({"error": tr("Avval izohni yozing.")}, status=400)
    if not mine.filter(text=text).exists():
        if mine.count() >= SavedComment.LIMIT:
            return JsonResponse({"error": tr("Tayyor izohlar {soni} tadan oshmaydi. Keraksizini o'chiring.", soni=SavedComment.LIMIT)}, status=400)
        mine.create(text=text)
    return _list(request)


@teacher_required
@require_POST
def comment_delete(request, pk):
    get_object_or_404(SavedComment, pk=pk, teacher=request.user).delete()
    return _list(request)
