"""Sayt tili: o'zbekcha (yangi alifbo) va ruscha."""
import ast
import re
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.template import Context, Template
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils.translation import override

from community.models import Notification
from community.notify import notify_many
from design.alphabet import to_new, to_new_html
from design.course_form import BUILTINS
from design.forms import BLOCK_INFO, BLOCK_ITEMS
from design.models import NavItem, SiteBlock, SiteText, SiteTranslation
from design.panel import PANEL_NAV
from design.phrases_ru import EDITOR_PHRASES, RU_PHRASES
from design.text_catalog import TEXT_GROUPS
from design.text_ru import RU_TEXTS
from design.texts import CYRILLIC, DEFAULTS, RU_BY_SOURCE, get_text, lazy_text, tr

from .helpers import PW, BaseTest, enroll, full_course, mk_user

ROOT = Path(settings.BASE_DIR)
APPS = ("accounts", "analytics", "assessments", "community", "courses", "design", "gamification", "ops", "telegram", "study", "privacy")
PLACEHOLDER = re.compile(r"\{\w+\}")
COOKIE = settings.LANGUAGE_COOKIE_NAME


class AlphabetTests(SimpleTestCase):
    def test_letters(self):
        for old, new in (("O'zbekiston", "Özbekiston"), ("o‘g‘il", "öğil"), ("Shahar", "Şahar"), ("CHIQISH", "ÇIQIŞ"), ("yangi", "yangi"),
                         ("ta'lim", "ta'lim"), ("she'r", "şe'r"), ("to'g'ri", "töğri")):
            self.assertEqual(to_new(old), new)
        self.assertEqual(to_new("Boşqaruv ötkir"), "Boşqaruv ötkir")                       # yangi alifboda yozilgani o'zgarmaydi

    def test_foreign_words_logins_and_addresses_stay(self):
        for text in ("Python cache", "Shift", "@shoh", "a.sharipov@mail.uz", "https://t.me/chat", "/kurslar/chiqish/", "Django'ga", "PUSH", "{topshiriq}"):
            self.assertEqual(to_new(text), text)

    def test_html_tags_and_code_stay(self):
        html = '<a href="/chiqish/" title="ish">Chiqish</a><pre>echo "ish"</pre><code>shox</code> ish'
        self.assertEqual(to_new_html(html), '<a href="/chiqish/" title="ish">Çiqiş</a><pre>echo "ish"</pre><code>shox</code> iş')


class TranslationTests(SimpleTestCase):
    """Har bir matnning ruschasi bor va undagi {belgilar} o'zbekchasi bilan bir xil."""

    def test_every_site_text(self):
        self.assertEqual(set(RU_TEXTS), set(DEFAULTS))
        for key, uz in DEFAULTS.items():
            self.check(uz, RU_TEXTS[key], key)
            self.assertEqual(PLACEHOLDER.findall(to_new(uz)), PLACEHOLDER.findall(uz), key)

    def test_every_phrase(self):
        for uz, ru in RU_PHRASES.items():
            self.check(uz, ru, uz)
            self.assertTrue(ru, uz)

    def check(self, uz, ru, name):
        forms = ru.split("|")
        self.assertIn(len(forms), (1, 3), name)
        for form in forms:
            self.assertEqual(set(PLACEHOLDER.findall(form)) - set(PLACEHOLDER.findall(uz)), set(), name)

    def sources(self):
        for path in ROOT.glob("templates/**/*"):
            if path.is_file():
                yield from ((path.name, text) for text in re.findall(r'\{% tr "([^"]*)"', path.read_text()))
        for path in (p for app in APPS for p in (ROOT / app).glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args:
                    yield from ((path.name, c.value) for c in ast.walk(node.args[0]) if isinstance(c, ast.Constant) and isinstance(c.value, str))
            for node in ast.walk(ast.parse(path.read_text())) if path.name in ("forms.py", "course_form.py") else ():
                names = [node.arg] if isinstance(node, ast.keyword) else [getattr(t, "attr", "") for t in getattr(node, "targets", ())]
                if {"label", "help_text", "empty_label"} & set(names) and isinstance(node.value, ast.Constant):
                    yield path.name, node.value.value
        for model in (m for app in APPS for m in apps.get_app_config(app).get_models()):
            yield from ((model.__name__, str(label)) for f in model._meta.fields for _, label in f.flatchoices or ()
                        if re.search("[a-z]{2}", str(label)) and f.name not in ("language",))
        yield from (("PANEL_NAV", text) for title, rows in PANEL_NAV for text in (title, *(row[0] for row in rows)))
        yield from (("TEXT_GROUPS", title) for title, _ in TEXT_GROUPS)
        yield from (("BLOCK_INFO", info[1]) for info in BLOCK_INFO.values())
        yield from (("BLOCK_ITEMS", info[0]) for info in BLOCK_ITEMS.values())
        yield from (("BUILTINS", row["label"]) for row in BUILTINS)

    def test_every_used_phrase_is_translated(self):
        found = {(place, text) for place, text in self.sources() if text not in ("", "value") and not CYRILLIC.search(text)}
        self.assertGreater(len(found), 200)
        self.assertEqual({row for row in found if row[1] not in RU_BY_SOURCE}, set())

    def test_every_editor_text_is_translated(self):
        js = (ROOT / "assets/src/rich-editor.js").read_text()
        used = set(re.findall(r""""([+−A-Z][^"<>]*(?:[ '…][^"<>]*))\"""", js))
        self.assertGreater(len(used), 50)
        self.assertEqual(used - set(EDITOR_PHRASES), set())


class PluralTests(BaseTest):
    def test_russian_plural(self):
        with override("ru"):
            for n, word in ((1, "модуль"), (3, "модуля"), (5, "модулей"), (11, "модулей"), (21, "модуль"), (112, "модулей"), ("?", "модулей")):
                self.assertEqual(tr("modul", n=n), word)
        self.assertEqual(tr("modul", n=3), "modul")


class TemplateValuesTests(BaseTest):
    def test_values_are_filled_and_escaped_in_uzbek(self):
        html = Template('{% load design_tags %}{% tr "{soni} ta foydalanuvchi" soni=n %}').render(Context({"n": "<b>"}))
        self.assertEqual(html, "&lt;b&gt; ta foydalanuvçi")


class SwitchTests(BaseTest):
    def setUp(self):
        self.s1 = mk_user("s1")

    def switch(self, code, **extra):
        return self.client.post(reverse("design:set_language"), {"til": code, "next": reverse("accounts:login"), **extra})

    def test_guest_switches_and_choice_survives_login(self):
        page = self.client.get(reverse("accounts:login"), headers={"accept-language": "ru"})
        self.assertContains(page, '<html lang="uz"')                                    # brauzer tili hisobga olinmaydi
        self.assertRedirects(self.switch("ru"), reverse("accounts:login"))
        self.assertContains(self.client.get(reverse("accounts:login")), '<html lang="ru"')
        self.client.post(reverse("accounts:login"), {"username": "s1", "password": PW})
        self.s1.refresh_from_db()
        self.assertEqual(self.s1.language, "ru")

    def test_account_language_beats_cookie(self):
        self.login(self.s1)
        self.switch("ru")
        self.client.cookies[COOKIE] = "uz"
        self.assertContains(self.client.get(reverse("courses:course_list")), '<html lang="ru"')

    def test_other_persons_cookie_does_not_change_account(self):
        get_user_model().objects.filter(pk=self.s1.pk).update(language="uz")
        self.client.cookies[COOKIE] = "ru"
        self.login(self.s1)
        self.assertContains(self.client.get(reverse("courses:course_list")), '<html lang="uz"')

    def test_bad_values(self):
        self.assertRedirects(self.switch("en", next="https://evil.example/"), "/", fetch_redirect_response=False)
        self.assertNotIn(COOKIE, self.client.cookies)
        self.assertEqual(self.client.get(reverse("design:set_language")).status_code, 405)

    def test_password_errors_are_uzbek(self):
        self.login(self.s1)
        page = self.client.get(reverse("accounts:password_change"))
        self.assertNotContains(page, "Your password")


class AdminTextTests(BaseTest):
    def setUp(self):
        self.admin = mk_user("boss", "admin")
        self.login(self.admin)

    def test_each_language_has_its_own_text(self):
        url = reverse("design:texts")
        self.client.post(url, {"menu.logout": "Tizimdan chiqish"})
        self.client.post(url + "?til=ru", {"menu.logout": "Выйти отсюда"})
        self.assertEqual(SiteText.objects.count(), 2)
        self.assertEqual(get_text("menu.logout"), "Tizimdan çiqiş")
        with override("ru"):
            self.assertEqual(get_text("menu.logout"), "Выйти отсюда")
        self.client.post(url, {"menu.logout": ""})
        self.assertEqual(SiteText.objects.get().language, "ru")

    def test_russian_admin_sees_right_tab(self):
        self.client.post(reverse("design:set_language"), {"til": "ru"})
        url = reverse("design:texts")
        self.assertContains(self.client.get(url), 'placeholder="Çiqiş"')
        self.assertRegex(self.client.get(url).content.decode(), 'aria-current="page">Узбекский')
        self.assertRegex(self.client.get(url + "?til=ru").content.decode(), 'aria-current="page">Русский')

    def test_own_content_is_translated_on_its_page(self):
        NavItem.objects.create(label="Kutubxona", url="/kutubxona/", show_admin=True)
        SiteBlock.objects.create(placement="landing", block_type="richtext", title="Aksiya", body="<p>Yangi oqim</p>", order=90)
        url = reverse("design:translations")
        rows = {r["source"]: r for g in self.client.get(url).context["groups"] for r in g["rows"]}
        self.client.post(url, {rows["Kutubxona"]["name"]: "Библиотека", rows["<p>Yangi oqim</p>"]["name"]: "<p>Новый поток</p><script>x</script>"})
        self.assertEqual(SiteTranslation.objects.count(), 2)
        self.assertContains(self.client.get(reverse("courses:course_list")), "Kutubxona")
        self.client.post(reverse("design:set_language"), {"til": "ru"})
        self.assertContains(self.client.get(reverse("courses:course_list")), "Библиотека")
        self.client.logout()
        self.client.cookies[COOKIE] = "ru"
        page = self.client.get(reverse("home"))
        self.assertContains(page, "<p>Новый поток</p>")
        self.assertNotContains(page, "<script>x")

    def test_only_admin_opens_translations(self):
        self.login(mk_user("t1", "teacher"))
        self.assertNotEqual(self.client.get(reverse("design:translations")).status_code, 200)


class MessageTests(BaseTest):
    def setUp(self):
        self.teacher, self.s1, self.s2 = mk_user("t1", "teacher"), mk_user("s1"), mk_user("s2")
        get_user_model().objects.filter(pk=self.s2.pk).update(language="ru")
        self.s2.refresh_from_db()

    def test_notification_in_recipients_language(self):
        notify_many([self.s1, self.s2], lazy_text("notice.module_opened", kurs="Python", modul="M1"), "/")
        uz, ru = Notification.objects.get(user=self.s1).text, Notification.objects.get(user=self.s2).text
        self.assertFalse(CYRILLIC.search(uz))
        self.assertTrue(CYRILLIC.search(ru))

    def test_password_letter(self):
        self.client.cookies[COOKIE] = "ru"
        self.client.post(reverse("accounts:password_reset"), {"email": self.s1.email})
        self.assertIn("восстановление пароля", mail.outbox[0].subject)
        self.assertIn("Здравствуйте", mail.outbox[0].body)

    def test_course_content_is_not_changed(self):
        ctx = full_course(self.teacher)
        ctx.t1.content = "<p>Shu yerda o'qituvchi matni</p>"
        ctx.t1.save()
        enroll(ctx.course, self.s1)
        self.login(self.teacher)
        self.assertContains(self.client.get(ctx.t1.get_absolute_url()), "<p>Shu yerda o'qituvchi matni</p>")
