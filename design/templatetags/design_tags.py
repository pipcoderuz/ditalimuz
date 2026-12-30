from django import template
from django.conf import settings
from django.utils.formats import localize
from django.utils.safestring import mark_safe

from design.dynamic import build_standalone_form
from design.models import SiteBlock
from design.panel import build_nav
from design.phrases_ru import EDITOR_PHRASES
from design.trail import build as build_trail, mark_current
from design.texts import DEFAULTS, get_text, language, tr, tr_html, word

register = template.Library()


def _values(values):
    """n — so'zning ruscha shaklini tanlaydigan son: u formatlanmaydi."""
    return {name: value if name == "n" else localize(value) for name, value in values.items()}


def _safe(text):
    # tutuq belgisi (') o'z holicha qoladi: teg faqat matnda va qo'shtirnoqli atributda ishlatiladi
    return mark_safe(text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


@register.simple_tag
def txt(key, **values):
    """{% txt "login.title" %} — admin o'zgartira oladigan yozuv (design/texts.py). Matn ham, qiymatlar ham HTML'dan himoyalanadi."""
    return _safe(get_text(key, **_values(values)))


@register.simple_tag
def nth(number, key):
    """{% nth forloop.counter "common.savol" %} — o'zbekcha «3-savol», ruscha «Вопрос 3»."""
    name = get_text(key, n=1)
    return _safe(f"{name[:1].upper()}{name[1:]} {number}" if language() == "ru" else f"{number}-{name}")


@register.simple_tag(name="tr")
def tr_tag(text, **values):
    """{% tr "Saqlash" %} — admin o'zgartirmaydigan yozuv (boshqaruv sahifalari). Ruschasi design/phrases_ru.py da."""
    return _safe(tr(text, **_values(values)))


@register.simple_tag
def site_language():
    return language()


@register.filter(name="word")
def word_filter(text):
    """{{ field.label|word }} — koddagi nomning admin o'zgartirgan ko'rinishi."""
    return word(text)


@register.filter
def word_html(html):
    """{{ block.body|word_html|rich }} — admin yozgan formatlangan matn joriy tilda."""
    return tr_html(html)


@register.simple_tag
def chat_limits():
    """Chat oynasi uchun fayl chegaralari (community/chat.py dagi bilan bir xil)."""
    from community.chat import MAX_CODE_LEN, MAX_FILES, MAX_LEN

    return mark_safe(f' data-max-files="{MAX_FILES}" data-max-mb="{settings.MAX_ZIP_MB}" data-max-text="{MAX_LEN}" data-max-code="{MAX_CODE_LEN}"')


@register.simple_tag
def js_texts(editor=False):
    """Skriptlar ko'rsatadigan qisqa xabarlar (assets/src/text.js); editor — matn muharriri tugmalari ham."""
    out = {key: get_text(key) for key in DEFAULTS if key.startswith("js.")}
    return {**out, **{text: tr(text) for text in EDITOR_PHRASES}} if editor else out


@register.simple_tag(takes_context=True)
def panel_nav(context):
    """Boshqaruvning chap menyusi: joriy bo'lim belgilangan."""
    return build_nav(context["request"])


@register.simple_tag(takes_context=True)
def trail(context):
    """Sahifaning yo'li (design/trail.py). Shu bilan birga tepadagi menyuda ochiq bo'lim belgilanadi."""
    if "request" not in context or context.template_name in ("403.html", "404.html"):     # yopiq sahifaning nomi ko'rinib qolmasin
        return None
    found = build_trail(context)
    mark_current(context.get("nav_items") or [], found, context["request"].path)
    return found


@register.simple_tag(takes_context=True)
def render_blocks(context, placement):
    """{% render_blocks 'landing' %} — shu joydagi faol, foydalanuvchiga ko'rinadigan bloklarni chizadi."""
    from django.template.loader import render_to_string

    request, user = context["request"], context["request"].user
    blocks = [b for b in SiteBlock.objects.filter(placement=placement, is_active=True).select_related("form").prefetch_related("items")
              if b.is_live() and b.visible_to(user)]
    out = []
    for block in blocks:
        ctx = {"block": block, "request": request, "user": user, "theme": context.get("theme")}
        if block.block_type == SiteBlock.Type.STATS:
            from accounts.models import User
            from courses.models import Course
            ctx["stats"] = {
                "courses": Course.objects.filter(is_published=True).count(),
                "students": User.objects.filter(role="student").count(),
                "teachers": User.objects.filter(role="teacher", approval_status="approved").count(),
            }
        if block.block_type == SiteBlock.Type.FORM and block.form_id and block.form.is_active:
            ctx["dyn_form"] = build_standalone_form(block.form)
        out.append(render_to_string(f"design/blocks/{block.block_type}.html", ctx, request=request))
    return mark_safe("".join(out))


@register.filter
def unit_field(field):
    """Son yonida turadigan birlik maydoni (muddat: 10 kun). Formada field.unit bilan beriladi."""
    return getattr(field.field, "unit", None)


@register.filter
def field_lang(field):
    """Maydon qaysi tildagi matn uchun: «uz», «ru» yoki bo'sh (tilga bog'liq emas). design/bilingual.py: BilingualFormMixin."""
    return getattr(field.field, "written_in", "")


@register.filter
def is_bilingual(form):
    """Formada ikki tilda yoziladigan maydon bormi."""
    return any(getattr(f, "written_in", "") for f in form.fields.values())


@register.filter
def shown_in_pair(field):
    """Maydon boshqasining yonida chiqadi, shuning uchun alohida qatori yo'q."""
    return getattr(field.field, "shown_in_pair", False)
