"""Boshqaruvning «Sayt ko'rinishi» sahifalari: menyu, yozuvlar, bloklar, rang va logotip."""
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required

from .forms import BLOCK_INFO, BLOCK_ITEMS, BlockForm, ItemFormSet, NavFormSet, ThemeForm
from .models import FormDefinition, NavItem, SiteBlock, SiteText, SiteTheme
from .texts import DEFAULTS, PLACEHOLDER, TEXT_GROUPS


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
            messages.success(request, "Menyu saqlandi. O'zgarish saytda darhol ko'rinadi.")
            return redirect("design:menu")
        messages.error(request, "Menyu saqlanmadi. Qizil bilan ko'rsatilgan joylarni to'g'rilang.")
    return render(request, "design/panel/menu.html", {"formset": formset, "rows": _menu_rows(formset), "links": link_suggestions()})


# ------------------------------------------------------------------ Yozuvlar
@admin_required
def texts(request):
    if request.method == "POST":
        saved = 0
        current = dict(SiteText.objects.values_list("key", "value"))
        with transaction.atomic():
            for key, default in DEFAULTS.items():
                if key not in request.POST:
                    continue
                value = " ".join(request.POST[key].split())[:300]
                if not value or value == default:
                    saved += SiteText.objects.filter(key=key).delete()[0]
                elif value != current.get(key):
                    SiteText.objects.update_or_create(key=key, defaults={"value": value})
                    saved += 1
        messages.success(request, f"{saved} ta yozuv yangilandi." if saved else "Hech narsa o'zgarmadi.")
        return redirect("design:texts")
    current = dict(SiteText.objects.values_list("key", "value"))
    groups = [{"title": title, "changed": sum(key in current for key, _, _ in rows),
               "rows": [{"key": key, "where": where, "default": default, "value": current.get(key, ""),
                         "values": ", ".join(m[0] for m in PLACEHOLDER.finditer(default)), "many": len(PLACEHOLDER.findall(default)) > 1} for key, where, default in rows]}
              for title, rows in TEXT_GROUPS]
    return render(request, "design/panel/texts.html", {"groups": groups})


# ------------------------------------------------------------------ Rang va logotip
@admin_required
def theme(request):
    form = ThemeForm(request.POST or None, request.FILES or None, instance=SiteTheme.get())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Sayt ko'rinishi yangilandi.")
        return redirect("accounts:design_center")
    return render(request, "design/panel/theme.html", {"form": form})


# ------------------------------------------------------------------ Sahifa bloklari
@admin_required
def blocks(request):
    rows = list(SiteBlock.objects.all())
    for b in rows:
        b.icon = BLOCK_INFO[b.block_type][0]
        b.live = b.is_live()
    places = [{"title": label, "blocks": [b for b in rows if b.placement == value]} for value, label in SiteBlock.Placement.choices]
    kinds = [{"value": value, "label": label, "icon": BLOCK_INFO[value][0], "info": BLOCK_INFO[value][1]} for value, label in SiteBlock.Type.choices]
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
            messages.success(request, "Blok saqlandi.")
            return redirect("design:blocks")
        messages.error(request, "Blok saqlanmadi. Qizil bilan ko'rsatilgan joylarni to'g'rilang.")
    return render(request, "design/panel/block_form.html", {
        "form": form, "formset": formset, "site_block": block, "icon": BLOCK_INFO[block.block_type][0],
        "items_title": BLOCK_ITEMS[block.block_type][0] if has_items else "", "links": link_suggestions(),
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
        messages.info(request, "Blok o'chirildi.")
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
