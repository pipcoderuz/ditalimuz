from django import forms
from django.utils.translation import override

from accounts.forms import StyledMixin
from courses.models import Topic
from design.bilingual import BilingualFormMixin, original
from design.texts import RU, UZ, get_text

from .models import BADGES, Achievement, badge_info
from .services import START_OFF, START_OWN, START_STANDARD

ICONS = ["⭐", "🌟", "🏆", "🥇", "🏅", "🎖️", "👑", "💎", "🎓", "📚", "🧠", "💡", "🚀", "⚡", "🔥", "🎯", "💪", "👣", "🐞", "💻", "🛠️", "🧩", "⏰", "🌱"]


class StartForm(forms.Form):
    """Kurs yaratish sahifasidagi tanlov."""

    achievements = forms.ChoiceField(required=False, choices=[(START_STANDARD, "ach.boshlash_tayyor"), (START_OWN, "ach.boshlash_ozim"), (START_OFF, "ach.boshlash_yoq")])

    def options(self):
        chosen = self["achievements"].value() or START_STANDARD
        return [{"value": value, "title": get_text(key), "help": get_text(f"{key}_izoh"), "checked": value == chosen}
                for value, key in self.fields["achievements"].choices]


class AchievementForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    class Meta:
        model = Achievement
        fields = ("icon", "title", "title_ru", "rule", "quiz", "assignment", "topic", "value", "description", "description_ru", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        course, f = self.instance.course, self.fields
        self.icons = ICONS if self.instance.icon in ICONS else [self.instance.icon, *ICONS]
        f["icon"] = forms.ChoiceField(choices=[(i, i) for i in self.icons])
        f["title"].required = True
        f["value"].required = False
        f["quiz"].queryset = course.quizzes.exclude(kind="pretest")
        f["assignment"].queryset = course.assignments.all()
        f["topic"].queryset = Topic.objects.filter(module__course=course).order_by("module__order", "module_id", "order", "id")
        f["quiz"].empty_label = get_text("ach.istalgan_test")
        f["assignment"].empty_label = get_text("ach.istalgan_topshiriq")
        f["topic"].empty_label = get_text("ach.istalgan_mavzu")
        if self.instance.pk:
            # tayyor yutuqda ustunlar bo'sh: forma ikkala tildagi tayyor yozuvni ko'rsatadi
            for name, both in self._standard().items():
                if not original(self.instance, name) and not getattr(self.instance, f"{name}_ru"):
                    self.initial.update({name: both[UZ], f"{name}_ru": both[RU]})
        self.pair_languages()
        self.style_fields()

    def _standard(self):
        """Tayyor yutuqning nomi va izohi: {maydon: {til: matn}}. O'qituvchining o'z yutug'ida bo'sh."""
        if self.instance.code not in BADGES:
            return {}
        found = {}
        for language in (UZ, RU):
            with override(language):
                info = badge_info(self.instance.code)
            for name, key in (("title", "title"), ("description", "desc")):
                found.setdefault(name, {})[language] = info[key]
        return found

    def clean(self):
        data = super().clean()
        rule, value = data.get("rule"), data.get("value")
        if rule in Achievement.SCORE_RULES and not (value and value <= 100):
            self.add_error("value", get_text("ach.ball_1_100"))
        elif rule in Achievement.COUNT_RULES and not (value and value <= 365):
            self.add_error("value", get_text("ach.son_1_365"))
        elif rule in Achievement.Rule.values and rule not in (*Achievement.SCORE_RULES, *Achievement.COUNT_RULES):
            data["value"] = 0
        # boshqa shartdan qolib ketgan tanlov saqlanmasin
        for name in {"quiz", "assignment", "topic"} - {Achievement.TARGETS.get(rule)}:
            data[name] = None
        # tayyor yutuqning nomi o'zgartirilmagan bo'lsa bo'sh qoladi: har kim uni o'z tilida ko'radi
        for name, both in self._standard().items():
            if data.get(name) in both.values() and data.get(f"{name}_ru") in ("", both[RU]):
                data[name] = data[f"{name}_ru"] = ""
        return data

    def save(self, commit=True):
        self.instance.specific = self.instance.target is not None
        return super().save(commit)
