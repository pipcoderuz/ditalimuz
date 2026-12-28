from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import Achievement, UserBadge

admin.site.register(UserBadge, type("UserBadgeAdmin", (ModelAdmin,), {
    "list_display": ("user", "achievement", "course", "awarded_at"), "list_select_related": ("user", "achievement", "course")}))
admin.site.register(Achievement, type("AchievementAdmin", (ModelAdmin,), {
    "list_display": ("__str__", "course", "rule", "value", "is_active"), "list_select_related": ("course",), "list_filter": ("is_active", "rule")}))
