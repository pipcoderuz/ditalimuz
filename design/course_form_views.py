"""Kurs formasini sozlash sahifasi (faqat administrator): maydon qo'shish, tahrirlash, tartiblash, olib tashlash va qaytarish."""
import json

from django import forms
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.forms import StyledMixin
from accounts.permissions import admin_required

from . import course_form as cf
from .models import FormFieldDef
from .texts import tr, word_choices

PAGE = "design:course_form"
T = FormFieldDef.Type


class FieldForm(StyledMixin, forms.ModelForm):
    """Bitta maydon sozlamasi. Asosiy maydonlarda faqat xavfsiz o'zgartirib bo'ladigan sozlamalar qoladi."""

    class Meta:
        model = FormFieldDef
        fields = ("label", "field_type", "choices_text", "placeholder", "help_text", "required", "half_width", "show_on_page", "in_catalog")
        widgets = {"choices_text": forms.Textarea(attrs={"rows": 4, "placeholder": "Boshlang'ich\nO'rta\nYuqori"})}
        labels = {"choices_text": "Variantlar (har qatorga bittadan)", "placeholder": "Maydon ichidagi maslahat", "help_text": "Maydon ostidagi izoh"}
        help_texts = {"choices_text": ""}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        fd = self.instance
        if fd.builtin:
            for name in ("choices_text", "show_on_page", "in_catalog"):
                del self.fields[name]
            if fd.key in cf.NEVER_REQUIRED:
                del self.fields["required"]
            types = cf.allowed_types(fd)
            if len(types) == 1:
                del self.fields["field_type"]
            else:
                self.fields["field_type"].choices = word_choices((t.value, t.label) for t in types)
            if fd.field_type in (T.DATE, T.CHECKBOX):
                del self.fields["placeholder"]

    def clean(self):
        data = super().clean()
        if data.get("field_type") in cf.CHOICE_TYPES and not (data.get("choices_text") or "").strip():
            self.add_error("choices_text", tr("Kamida bitta variant yozing."))
        return data


def _page(request, add_form=None, edit_form=None, status=200):
    definition, used = cf.get_definition(), cf.usage()
    rows, removed = [], []
    for fd in definition.fields.all():
        fd.used = used.get(fd.key, 0)
        if fd.is_active:
            opened = edit_form is not None and edit_form.instance.pk == fd.pk
            rows.append({"fd": fd, "open": opened, "locked": fd.key in cf.LOCKED and fd.builtin,
                         "form": edit_form if opened else FieldForm(instance=fd, prefix=f"f{fd.pk}")})
        else:
            removed.append(fd)
    return render(request, "design/course_form.html", {
        "rows": rows, "removed": removed, "add_form": add_form or FieldForm(prefix="new"), "add_open": add_form is not None,
    }, status=status)


def _field(pk):
    return get_object_or_404(cf.get_definition().fields, pk=pk)


@admin_required
def course_form(request):
    if request.method != "POST":
        return _page(request)
    form = FieldForm(request.POST, prefix="new")
    if not form.is_valid():
        return _page(request, add_form=form)
    fd = form.save(commit=False)
    fd.form = cf.get_definition()
    fd.key, fd.order = cf.new_key(fd.form, fd.label), cf.next_order(fd.form)
    fd.save()
    messages.success(request, tr("«{maydon}» qo'shildi. Endi u kurs yaratish formasida chiqadi.", maydon=fd.label))
    return redirect(PAGE)


@admin_required
@require_POST
def field_edit(request, pk):
    fd = _field(pk)
    old_type = fd.field_type
    form = FieldForm(request.POST, instance=fd, prefix=f"f{fd.pk}")
    if not form.is_valid():
        return _page(request, edit_form=form)
    fd = form.save()
    text = "«{maydon}» yangilandi. Kurslarga avval yozilgan ma'lumot saqlanib qoldi." if fd.field_type != old_type else "«{maydon}» yangilandi."
    messages.success(request, tr(text, maydon=fd.label))
    return redirect(PAGE)


@admin_required
@require_POST
def field_remove(request, pk):
    fd = _field(pk)
    if fd.builtin and fd.key in cf.LOCKED:
        messages.error(request, tr("«{maydon}» maydonisiz kurs yaratib bo'lmaydi.", maydon=fd.label))
        return redirect(PAGE)
    fd.is_active = False
    fd.save(update_fields=["is_active"])
    messages.success(request, tr("«{maydon}» formadan olib tashlandi. Kurslardagi ma'lumoti saqlandi, uni quyidan qaytarishingiz mumkin.", maydon=fd.label))
    return redirect(PAGE)


@admin_required
@require_POST
def field_restore(request, pk):
    fd = _field(pk)
    fd.is_active, fd.order = True, cf.next_order(fd.form)
    fd.save(update_fields=["is_active", "order"])
    messages.success(request, tr("«{maydon}» formaga qaytarildi.", maydon=fd.label))
    return redirect(PAGE)


@admin_required
@require_POST
def field_delete(request, pk):
    """Butunlay o'chirish: faqat olib tashlangan, admin qo'shgan va hech qaysi kursda to'ldirilmagan maydon uchun."""
    fd = _field(pk)
    if fd.builtin or fd.is_active or cf.usage().get(fd.key):
        messages.error(request, tr("«{maydon}» maydonida kurslarning ma'lumoti bor, shuning uchun u butunlay o'chirilmaydi.", maydon=fd.label))
    else:
        fd.delete()
        messages.info(request, tr("«{maydon}» butunlay o'chirildi.", maydon=fd.label))
    return redirect(PAGE)


@admin_required
@require_POST
def field_order(request):
    try:
        ids = [int(i) for i in json.loads(request.body)["ids"]]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": tr("Tartib noto'g'ri yuborildi.")}, status=400)
    fields = {f.pk: f for f in cf.active_fields()}
    if sorted(ids) != sorted(fields):
        return JsonResponse({"error": tr("Maydonlar boshqa oynada o'zgargan. Sahifani yangilang.")}, status=409)
    for n, pk in enumerate(ids, start=1):
        fields[pk].order = n
    FormFieldDef.objects.bulk_update(fields.values(), ["order"])
    return JsonResponse({"ok": True})
