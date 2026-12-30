"""Boshqaruv (/boshqaruv/) — admin ishlaydigan yagona joyning chap menyusi va Unfold uchun brend."""
from django.urls import NoReverseMatch, reverse

from .texts import tr

# (guruh, [(nomi, belgi, url nomi, shu bo'limga tegishli boshqa url nomlari), ...])
# Manzili hali mavjud bo'lmagan band ko'rsatilmaydi.
PANEL_NAV = [
    ("Kundalik ishlar", [
        ("Umumiy", "🏠", "accounts:admin_panel", ()),
        ("Foydalanuvchilar", "👥", "accounts:users", ("accounts:user_create", "accounts:user_edit")),
        ("Hisobni o'chirish so'rovlari", "🗑️", "privacy:requests", ()),
        ("Biz bilan aloqa", "🎧", "community:support", ()),
        ("Kurslar", "📚", "courses:course_list", ()),
        ("Statistika", "📊", "analytics:overview", ()),
    ]),
    ("Sayt ko'rinishi", [
        ("Menyu", "🧭", "design:menu", ()),
        ("Yozuvlar", "🔤", "design:texts", ()),
        ("Ruscha tarjimalar", "🌐", "design:translations", ()),
        ("Sahifa bloklari", "🧩", "design:blocks", ("design:block_create", "design:block_edit")),
        ("Rang va logotip", "🎨", "accounts:design_center", ()),
    ]),
    ("Formalar", [
        ("Kurs formasi", "🛠️", "design:course_form", ()),
        ("Formalar", "📝", "admin:design_formdefinition_changelist", ()),
        ("Forma javoblari", "📥", "admin:design_formsubmission_changelist", ()),
    ]),
    ("Sozlash", [
        ("O'qitish va chat", "⚙️", "accounts:settings_update", ()),
        ("Chat javobgarlari", "💬", "accounts:chat_routing", ()),
        ("Maxfiylik sahifasi", "🔏", "privacy:policy_edit", ()),
        ("Server holati", "🩺", "ops:server", ()),
        ("Telegram", "✈️", "telegram:panel", ()),
        ("Kengaytirilgan boshqaruv", "🗄️", "admin:index", ()),
    ]),
]


def build_nav(request):
    current = request.resolver_match.view_name if request.resolver_match else ""
    groups = []
    for title, rows in PANEL_NAV:
        items = []
        for label, icon, name, related in rows:
            try:
                url = reverse(name)
            except NoReverseMatch:
                continue
            items.append({"label": tr(label), "icon": icon, "url": url, "active": current == name or current in related})
        groups.append({"title": tr(title), "links": items})
    return groups


def site_name(request=None):
    from .models import SiteTheme

    return SiteTheme.get().site_name


def site_colors(request=None):
    """Unfold ham saytning asosiy rangida bo'lsin."""
    from .models import SiteTheme

    return {str(shade): rgb for shade, rgb in SiteTheme.get().palette().items()}
