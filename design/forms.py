"""Boshqaruvdagi formalar: menyu, sahifa bloklari, rang va logotip."""
from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile

from accounts.forms import StyledMixin
from accounts.images import prepare_image
from accounts.richtext import RichTextFormField

from .models import BlockItem, NavItem, SiteBlock, SiteTheme, clean_link
from .texts import tr, word, word_choices

AUDIENCE = ("show_anonymous", "show_student", "show_teacher", "show_admin")


class LinkField(forms.CharField):
    """Havola: xavfsiz manzil, https:// yozilmagan bo'lsa o'zi qo'shiladi."""

    def __init__(self, **kwargs):
        kwargs.setdefault("widget", forms.TextInput(attrs={"placeholder": "/kurslar/ yoki https://…", "list": "links"}))
        super().__init__(**{"max_length": 300, "required": False, **kwargs})

    def clean(self, value):
        return clean_link(super().clean(value))


# ------------------------------------------------------------------ Menyu
class NavItemForm(StyledMixin, forms.ModelForm):
    url = LinkField(label="Havola")

    class Meta:
        model = NavItem
        fields = ("icon", "label", "route", "url", "parent", "new_tab", "badge", "order", "is_active", *AUDIENCE)
        widgets = {"order": forms.HiddenInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        self.fields["icon"].widget.attrs.update({"placeholder": "🙂", "aria-label": tr("Belgi (emoji)")})
        self.fields["label"].widget.attrs.update({"placeholder": tr("Menyudagi nomi"), "aria-label": tr("Nomi")})
        route = self.fields["route"]
        route.choices = [("", tr("Boshqa havola…"))] + word_choices(c for c in route.choices if c[0])
        route.widget.attrs.update({"data-route": "", "aria-label": tr("Qaysi sahifani ochadi")})
        self.fields["parent"].empty_label = tr("Yuqori menyuda turadi")
        self.fields["parent"].label = "Qaysi band ichida ochiladi"
        parents = NavItem.objects.filter(parent__isnull=True)
        self.fields["parent"].queryset = parents.exclude(pk=self.instance.pk) if self.instance.pk else parents
        self.fields["parent"].label_from_instance = lambda item: word(item.label)

    def clean_order(self):
        value = self.cleaned_data.get("order")
        return 999 if value is None else value          # JavaScript ishlamasa, yangi band oxiriga tushadi

    def clean(self):
        data = super().clean()
        if data.get("route"):
            data["url"] = ""                            # ichki sahifa tanlangan bo'lsa, eski havola qolib ketmasin
        return data


class BaseNavFormSet(forms.BaseModelFormSet):
    def save(self, commit=True):
        """O'chirilgan bandning ichki bandlari yo'qolmaydi, yuqori menyuga chiqadi."""
        gone = {f.instance.pk for f in self.deleted_forms if f.instance.pk}
        NavItem.objects.filter(parent__in=gone).update(parent=None)
        for form in self.forms:
            if form.instance.parent_id in gone:
                form.instance.parent = None
        return super().save(commit)


NavFormSet = forms.modelformset_factory(NavItem, form=NavItemForm, formset=BaseNavFormSet, extra=0, can_delete=True)


# ------------------------------------------------------------------ Rang va logotip
class ThemeForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = SiteTheme
        fields = ("site_name", "tagline", "logo", "favicon", "primary_color", "default_mode", "footer_text")
        widgets = {"primary_color": forms.TextInput(attrs={"type": "color"})}
        labels = {"favicon": "Brauzer yorlig'idagi belgi (favicon)", "default_mode": "Yorug' yoki qorong'i ko'rinish"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["primary_color"].widget.attrs["class"] = "h-11 w-24 cursor-pointer rounded-xl border border-slate-300 bg-white p-1 dark:border-slate-600 dark:bg-slate-900"

    def _image(self, name, side):
        f = self.cleaned_data.get(name)
        if not isinstance(f, UploadedFile):             # o'zgarmagan yoki olib tashlangan
            return f
        content, ext = prepare_image(f, max_side=side)
        content.name = f"{name}{ext}"
        return content

    def clean_logo(self):
        return self._image("logo", 600)

    def clean_favicon(self):
        return self._image("favicon", 256)


# ------------------------------------------------------------------ Sahifa bloklari
T = SiteBlock.Type
# Har bir turda faqat shu tur haqiqatan ko'rsatadigan maydonlar chiqadi (templates/design/blocks/ ga qarang)
BLOCK_FIELDS = {
    T.HERO: ("title", "subtitle", "body", "button_label", "button_url", "style"),
    T.FEATURES: ("title", "subtitle"),
    T.RICHTEXT: ("title", "body", "image", "button_label", "button_url", "style"),
    T.STEPS: ("title", "subtitle"),
    T.FAQ: ("title",),
    T.STATS: ("title",),
    T.CTA: ("title", "subtitle", "button_label", "button_url", "style"),
    T.BANNER: ("title", "subtitle", "button_label", "button_url", "style"),
    T.FORM: ("title", "subtitle", "form"),
}
BLOCK_ITEMS = {                                         # tur: (bo'lim nomi, element maydonlari)
    T.FEATURES: ("Kartalar", ("icon", "title", "text", "url")),
    T.STEPS: ("Bosqichlar", ("icon", "title", "text")),
    T.FAQ: ("Savol va javoblar", ("title", "text")),
}
BLOCK_INFO = {                                          # tur: (belgi, admin uchun izoh)
    T.HERO: ("🚀", "Bosh sahifa tepasidagi katta sarlavha, matn va tugma"),
    T.FEATURES: ("🗂️", "Belgi, sarlavha va qisqa matnli kartalar"),
    T.RICHTEXT: ("📄", "Istalgan matn, rasm, jadval yoki video"),
    T.STEPS: ("🪜", "Raqamlangan bosqichlar: 1, 2, 3"),
    T.FAQ: ("❓", "Bosilganda ochiladigan savol va javoblar"),
    T.STATS: ("🔢", "Kurs, talaba va o'qituvchilar soni, o'zi yangilanadi"),
    T.CTA: ("📣", "Sarlavha va bitta katta tugma"),
    T.BANNER: ("🔔", "Sayt tepasidagi bir qatorli e'lon"),
    T.FORM: ("📝", "«Formalar» bo'limida tuzilgan forma"),
}


class BlockForm(StyledMixin, forms.ModelForm):
    button_url = LinkField(label="Tugma bosilganda ochiladigan havola")

    class Meta:
        model = SiteBlock
        fields = ("title", "subtitle", "body", "image", "button_label", "button_url", "form", "style",
                  "placement", "is_active", *AUDIENCE, "show_from", "show_until")
        field_classes = {"body": RichTextFormField}
        widgets = {name: forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M") for name in ("show_from", "show_until")}
        labels = {"form": "Qaysi forma", "style": "Rangi", "is_active": "Saytda ko'rinsin", "placement": "Qayerda turadi"}
        help_texts = {"form": ""}

    CONTENT = ("title", "subtitle", "body", "image", "button_label", "button_url", "form", "style")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self.instance.block_type
        for name in self.CONTENT:
            if name not in BLOCK_FIELDS[kind]:
                del self.fields[name]
        if kind == T.BANNER:                            # e'lon faqat sayt tepasida chiqadi
            del self.fields["placement"]
            self.instance.placement = SiteBlock.Placement.BANNER
        elif self.instance.placement != SiteBlock.Placement.BANNER:
            self.fields["placement"].choices = word_choices(c for c in SiteBlock.Placement.choices if c[0] != SiteBlock.Placement.BANNER)
        if "form" in self.fields:
            self.fields["form"].required = True
            self.fields["form"].queryset = self.fields["form"].queryset.filter(purpose="custom")

    def content_fields(self):
        return [self[n] for n in self.CONTENT if n in self.fields]

    def clean_image(self):
        f = self.cleaned_data.get("image")
        if not isinstance(f, UploadedFile):
            return f
        content, ext = prepare_image(f)
        content.name = f"blok{ext}"
        return content

    def clean(self):
        data = super().clean()
        if data.get("show_from") and data.get("show_until") and data["show_until"] <= data["show_from"]:
            self.add_error("show_until", ValidationError(tr("Tugash vaqti boshlanishidan keyin bo'lsin.")))
        return data


class BlockItemForm(StyledMixin, forms.ModelForm):
    url = LinkField(label="Havola")

    class Meta:
        model = BlockItem
        fields = ("icon", "title", "text", "url", "order")
        widgets = {"order": forms.HiddenInput(), "text": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        for name in ("icon", "url"):
            if name not in BLOCK_ITEMS[kind][1]:
                del self.fields[name]
        if "url" in self.fields:
            self.fields["url"].widget.attrs["placeholder"] = tr("Bosilganda ochiladigan havola (ixtiyoriy)")
        for name, text in (("icon", "🙂"), ("title", tr("Savol" if kind == T.FAQ else "Sarlavha")), ("text", tr("Javob" if kind == T.FAQ else "Matn"))):
            if name in self.fields:
                self.fields[name].widget.attrs.update({"placeholder": text, "aria-label": text})

    def clean_order(self):
        value = self.cleaned_data.get("order")
        return 999 if value is None else value


ItemFormSet = forms.inlineformset_factory(SiteBlock, BlockItem, form=BlockItemForm, extra=0, can_delete=True)
