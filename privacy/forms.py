import re

from django import forms

from accounts.forms import StyledMixin
from accounts.richtext import RichTextFormField, html_to_plain
from design.texts import get_text, tr

from .models import Policy

BLANK = re.compile(r"\[[^\[\]]{3,}\]")


def blanks(*texts):
    """Qoralamada to'ldirilmay qolgan [kvadrat qavs]lar."""
    return [found for text in texts for found in BLANK.findall(html_to_plain(text))]


class PolicyForm(StyledMixin, forms.ModelForm):
    text_uz = RichTextFormField(label="O'zbekcha matn")
    text_ru = RichTextFormField(label="Ruscha matn")

    class Meta:
        model = Policy
        fields = ("text_uz", "text_ru")


class DeleteAccountForm(StyledMixin, forms.Form):
    reason = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}), strip=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].label, self.fields["password"].label = get_text("erase.reason"), get_text("erase.password")


class RejectForm(forms.Form):
    answer = forms.CharField(max_length=500, error_messages={"required": ""})

    def error(self):
        return tr("Rad etish sababini yozing (500 belgigacha).")
