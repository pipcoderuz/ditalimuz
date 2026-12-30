from accounts.models import PlatformSettings

from .models import NavItem, SiteBlock, SiteTheme


def site(request):
    """Barcha shablonlar uchun: tema, navbar daraxti, e'lon va pastki qism bloklari."""
    theme = SiteTheme.get()
    user = request.user
    forum_on = user.is_authenticated and PlatformSettings.get().forum_enabled
    items = [i for i in NavItem.objects.filter(is_active=True).select_related("parent")
             if i.visible_to(user) and (forum_on or i.route != "community:thread_list")]
    top = [i for i in items if i.parent_id is None]
    for item in items:
        item.visible_children, item.current = [], False      # current ni {% trail %} belgilaydi
    for item in top:
        item.visible_children = [c for c in items if c.parent_id == item.id]
    top = [i for i in top if i.visible_children or i.href != "#"]      # hech qayerga olib bormaydigan band ko'rinmaydi
    blocks = [b for b in SiteBlock.objects.filter(placement__in=["banner", "footer"], is_active=True).prefetch_related("items")
              if b.is_live() and b.visible_to(user)]
    return {
        "theme": theme,
        "theme_palette": theme.palette(),
        "nav_items": top,
        "forum_on": forum_on,
        "banner_blocks": [b for b in blocks if b.placement == "banner"],
        "footer_blocks": [b for b in blocks if b.placement == "footer"],
    }
