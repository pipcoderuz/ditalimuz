"""Boshqaruvning «Sayt ko'rinishi» sahifalari: menyu, yozuvlar, bloklar, rang va logotip."""
import re

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from accounts.richtext import clean_html

from .forms import BLOCK_INFO, BLOCK_ITEMS, BlockForm, ItemFormSet, NavFormSet, ThemeForm
from .alphabet import to_new, to_new_html
from .models import FormDefinition, NavItem, SiteBlock, SiteText, SiteTheme, SiteTranslation
from .texts import DEFAULTS, PLACEHOLDER, RU, RU_BY_SOURCE, RU_TEXTS, TEXT_GROUPS, UZ, digest, language, tr


def link_suggestions():
    """Havola maydonida taklif qilinadigan manzillar: chop etilgan kurslar va mustaqil formalar."""
    from courses.models import Course

    links = [(c.get_absolute_url(), c.title) for c in Course.objects.filter(is_published=True)[:50]]
    links += [(reverse("design:public_form", args=[f.slug]), f.title)
              for f in FormDefinition.objects.filter(purpose=FormDefinition.Purpose.CUSTOM, is_active=True)]
    return links


# ------------------------------------------------------------------ Menyu
def _menu_rows(formset):
    """Bandlar menyudagidek tartibda: har bir band, ostida uning ichki bandlari."""
    forms = list(formset)
    top = [f for f in forms if not f.instance.parent_id]
    rows = []
    for f in top:
        children = [c for c in forms if f.instance.pk and c.instance.parent_id == f.instance.pk]
        f.dead = bool(f.instance.pk) and f.instance.href == "#" and not children
        rows += [f, *children]
    return rows + [f for f in forms if f not in rows]


@admin_required
def menu(request):
    formset = NavFormSet(request.POST or None, queryset=NavItem.objects.all(), prefix="nav")
    if request.method == "POST":
        if formset.is_valid():
            with transaction.atomic():
                formset.save()
            messages.success(request, tr("Menyu saqlandi. O'zgarish saytda darhol ko'rinadi."))
            return redirect("design:menu")
        messages.error(request, tr("Menyu saqlanmadi. Qizil bilan ko'rsatilgan joylarni to'g'rilang."))
    return render(request, "design/panel/menu.html", {"formset": formset, "rows": _menu_rows(formset), "links": link_suggestions()})


# ------------------------------------------------------------------ Yozuvlar
@admin_required
def texts(request):
    """Doimiy yozuvlar, har bir til alohida: ?til=ru — ruschasi."""
    lang = RU if request.GET.get("til") == RU else UZ
    page = reverse("design:texts") + (f"?til={RU}" if lang == RU else "")
    current = dict(SiteText.objects.filter(language=lang).values_list("key", "value"))
    originals = RU_TEXTS if lang == RU else {key: to_new(text) for key, text in DEFAULTS.items()}
    if request.method == "POST":
        saved = 0
        with transaction.atomic():
            for key, original in originals.items():
                if key not in request.POST:
                    continue
                value = " ".join(request.POST[key].split())[:300]
                if not value or value in (original, DEFAULTS[key]):
                    saved += SiteText.objects.filter(key=key, language=lang).delete()[0]
                elif value != current.get(key):
                    SiteText.objects.update_or_create(key=key, language=lang, defaults={"value": value})
                    saved += 1
        messages.success(request, tr("{soni} ta yozuv yangilandi.", soni=saved) if saved else tr("Hech narsa o'zgarmadi."))
        return redirect(page)
    groups = [{"title": title, "changed": sum(key in current for key, _, _ in rows),
               "rows": [{"key": key, "where": where, "label": to_new(default) if lang == RU else RU_TEXTS[key] if language() == RU else to_new(where), "default": originals[key], "value": current.get(key, ""),
                         "values": ", ".join(m[0] for m in PLACEHOLDER.finditer(default)), "many": len(PLACEHOLDER.findall(default)) > 1,
                         "plural": originals[key].count("|") == 2} for key, where, default in rows]}
              for title, rows in TEXT_GROUPS]
    return render(request, "design/panel/texts.html", {"groups": groups, "text_lang": lang})


# ------------------------------------------------------------------ Admin yozgan matnlarning ruschasi
def _content_texts():
    """Menyu, blok va formalardagi matnlar: [(bo'lim, [(matn, formatlanganmi), ...]), ...]. Bir xil matn bir marta so'raladi."""
    theme = SiteTheme.get()
    pages, forms = [], []
    for block in SiteBlock.objects.prefetch_related("items"):
        pages += [(block.title, False), (block.subtitle, False), (block.body, True), (block.button_label, False)]
        for item in block.items.all():
            pages += [(item.title, False), (item.text, False)]
    for form in FormDefinition.objects.prefetch_related("fields"):
        if form.purpose == FormDefinition.Purpose.CUSTOM:
            forms += [(form.title, False), (form.description, True), (form.submit_label, False), (form.success_message, False)]
        for field in form.fields.all():
            if field.is_active:
                forms += [(text, False) for text in (field.label, field.placeholder, field.help_text, *field.choices)]
    seen, groups = set(), []
    for title, rows in (("Menyu", [(label, False) for label in NavItem.objects.values_list("label", flat=True)]),
                        ("Sahifa bloklari", pages), ("Formalar", forms), ("Rang va logotip", [(theme.tagline, False), (theme.footer_text, False)])):
        unique = []
        for text, rich in rows:
            if text and text not in seen and re.search(r"[^\W\d_]", text):
                seen.add(text)
                unique.append((text, rich))
        groups.append((title, unique))
    return groups


@admin_required
def translations(request):
    current = dict(SiteTranslation.objects.values_list("digest", "value"))
    groups = []
    for title, texts_ in _content_texts():
        rows = [{"name": digest(text), "source": text, "uzbek": to_new_html(text) if rich else to_new(text), "rich": rich,
                 "default": RU_BY_SOURCE.get(text, ""), "value": current.get(digest(text), "")} for text, rich in texts_]
        groups.append({"title": title, "rows": rows, "missing": sum(not r["value"] and not r["default"] for r in rows)})
    if request.method == "POST":
        saved = 0
        with transaction.atomic():
            for row in (r for g in groups for r in g["rows"]):
                if row["name"] not in request.POST:
                    continue
                value = request.POST[row["name"]].strip()
                value = clean_html(value) if row["rich"] else value
                if not value or value == row["default"]:
                    saved += SiteTranslation.objects.filter(digest=row["name"]).delete()[0]
                elif value != row["value"]:
                    SiteTranslation.objects.update_or_create(digest=row["name"], defaults={"source": row["source"], "value": value})
                    saved += 1
        messages.success(request, tr("{soni} ta tarjima saqlandi.", soni=saved) if saved else tr("Hech narsa o'zgarmadi."))
        return redirect("design:translations")
    return render(request, "design/panel/translations.html", {"groups": groups})


# ------------------------------------------------------------------ Rang va logotip
@admin_required
def theme(request):
    form = ThemeForm(request.POST or None, request.FILES or None, instance=SiteTheme.get())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, tr("Sayt ko'rinishi yangilandi."))
        return redirect("accounts:design_center")
    return render(request, "design/panel/theme.html", {"form": form})


# ------------------------------------------------------------------ Sahifa bloklari
@admin_required
def blocks(request):
    rows = list(SiteBlock.objects.all())
    for b in rows:
        b.icon = BLOCK_INFO[b.block_type][0]
        b.live = b.is_live()
    places = [{"title": tr(label), "blocks": [b for b in rows if b.placement == value]} for value, label in SiteBlock.Placement.choices]
    kinds = [{"value": value, "label": tr(label), "icon": BLOCK_INFO[value][0], "info": tr(BLOCK_INFO[value][1])} for value, label in SiteBlock.Type.choices]
    return render(request, "design/panel/blocks.html", {"places": places, "kinds": kinds})


def _block_form(request, block):
    has_items = block.block_type in BLOCK_ITEMS
    form = BlockForm(request.POST or None, request.FILES or None, instance=block)
    formset = ItemFormSet(request.POST or None, instance=block, prefix="items", form_kwargs={"kind": block.block_type}) if has_items else None
    if request.method == "POST":
        if form.is_valid() and (formset is None or formset.is_valid()):
            with transaction.atomic():
                if not block.pk:
                    block.order = SiteBlock.objects.filter(placement=block.placement).count() + 1
                form.save()
                if formset is not None:
                    formset.save()
            messages.success(request, tr("Blok saqlandi."))
            return redirect("design:blocks")
        messages.error(request, tr("Blok saqlanmadi. Qizil bilan ko'rsatilgan joylarni to'g'rilang."))
    return render(request, "design/panel/block_form.html", {
        "form": form, "formset": formset, "site_block": block, "icon": BLOCK_INFO[block.block_type][0],
        "items_title": tr(BLOCK_ITEMS[block.block_type][0]) if has_items else "", "links": link_suggestions(),
        "form_missing": block.block_type == SiteBlock.Type.FORM and not form.fields["form"].queryset.exists(),
    })


@admin_required
def block_create(request, kind):
    if kind not in SiteBlock.Type.values:
        return redirect("design:blocks")
    return _block_form(request, SiteBlock(block_type=kind))


@admin_required
def block_edit(request, pk):
    return _block_form(request, get_object_or_404(SiteBlock, pk=pk))


@admin_required
@require_POST
def block_action(request, pk, action):
    block = get_object_or_404(SiteBlock, pk=pk)
    if action == "toggle":
        block.is_active = not block.is_active
        block.save(update_fields=["is_active"])
    elif action == "delete":
        block.delete()
        messages.info(request, tr("Blok o'chirildi."))
    elif action in ("up", "down"):
        siblings = list(SiteBlock.objects.filter(placement=block.placement))
        i = siblings.index(block)
        j = i - 1 if action == "up" else i + 1
        if 0 <= j < len(siblings):
            siblings[i], siblings[j] = siblings[j], siblings[i]
            for order, b in enumerate(siblings, start=1):
                b.order = order
            SiteBlock.objects.bulk_update(siblings, ["order"])
    return redirect("design:blocks")
