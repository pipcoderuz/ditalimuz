"""Boshqaruv: menyu, yozuvlar, bloklar, rang va logotip, foydalanuvchilar."""
import re
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import authenticate
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.forms import PanelUserForm
from accounts.models import User
from assessments.models import Quiz
from community import chat
from community.models import ChatMessage, ChatRoom, Notification
from courses.services import notify_module_unlocked
from design.models import BlockItem, NavItem, SiteBlock, SiteText, SiteTheme
from design.texts import DEFAULTS, TEXT_GROUPS, default_text, get_text

from .helpers import BaseTest, enroll, full_course, mk_user, open_forum

APPS = ("accounts", "analytics", "assessments", "community", "courses", "design", "gamification")
AUDIENCE = ("show_anonymous", "show_student", "show_teacher", "show_admin")


class PanelTest(BaseTest):
    def setUp(self):
        self.admin, self.teacher, self.s1 = mk_user("boss", "admin"), mk_user("t1", "teacher"), mk_user("s1")
        self.login(self.admin)

    def header(self, user):
        self.login(user)
        html = self.client.get(reverse("courses:course_list")).content.decode().split("</header>")[0]
        self.login(self.admin)
        return html


class AccessTests(PanelTest):
    def test_only_admin(self):
        block = SiteBlock.objects.first()
        urls = [reverse(n) for n in ("design:menu", "design:texts", "design:blocks", "accounts:users", "accounts:user_create", "accounts:settings_update")]
        urls += [reverse("design:block_edit", args=[block.pk]), reverse("design:block_create", args=["faq"]), reverse("accounts:user_edit", args=[self.s1.pk])]
        for user in (self.teacher, self.s1):
            self.login(user)
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 403, url)
                self.assertEqual(self.client.post(url, {}).status_code, 403, url)
            self.assertEqual(self.client.post(reverse("design:block_action", args=[block.pk, "delete"])).status_code, 403)
        self.client.logout()
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302, url)


class MenuTests(PanelTest):
    def setUp(self):
        super().setUp()
        open_forum()

    def post(self, change=None, new=(), delete=()):
        """Sahifadagi formaning o'zini yuboradi; change = {nomi: {maydon: qiymat}}."""
        items, data = list(NavItem.objects.all()), {}
        for i, item in enumerate(items):
            row = {"id": item.pk, "icon": item.icon, "label": item.label, "route": item.route, "url": item.url, "parent": item.parent_id or "",
                   "badge": item.badge, "order": item.order, **{f: "on" for f in ("new_tab", "is_active", *AUDIENCE) if getattr(item, f)},
                   **(change or {}).get(item.label, {})}
            if item.label in delete:
                row["DELETE"] = "on"
            data.update({f"nav-{i}-{k}": v for k, v in row.items()})
        for i, row in enumerate(new, start=len(items)):
            data.update({f"nav-{i}-{k}": v for k, v in {"is_active": "on", "show_student": "on", "order": 50, **row}.items()})
        data.update({"nav-TOTAL_FORMS": len(items) + len(new), "nav-INITIAL_FORMS": len(items)})
        return self.client.post(reverse("design:menu"), data)

    def test_rename_and_reorder(self):
        self.assertRedirects(self.post({"Kurslar": {"label": "Darsliklar"}, "Forum": {"order": 0}}), reverse("design:menu"))
        head = self.header(self.s1).split("<body")[1]
        self.assertIn("Darsliklar", head)
        self.assertNotIn("Kurslar", head)
        self.assertLess(head.index("Forum"), head.index("Darsliklar"))

    def test_add_external_link_gets_https(self):
        self.post(new=[{"label": "Telegram", "url": "t.me/kanal"}])
        self.assertEqual(NavItem.objects.get(label="Telegram").url, "https://t.me/kanal")

    def test_unsafe_link_rejected(self):
        resp = self.post(new=[{"label": "Yomon", "url": "javascript:alert(1)"}])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "boşlansin")
        self.assertFalse(NavItem.objects.filter(label="Yomon").exists())

    def test_page_choice_clears_old_url(self):
        self.post({"Imkoniyatlar": {"route": "courses:course_list"}})
        self.assertEqual(NavItem.objects.get(label="Imkoniyatlar").url, "")

    def test_dropdown_two_levels_only(self):
        kurs, forum = NavItem.objects.get(label="Kurslar"), NavItem.objects.get(label="Forum")
        self.post({"Forum": {"parent": kurs.pk}})
        forum.refresh_from_db()
        self.assertEqual(forum.parent, kurs)
        stat = NavItem.objects.get(label="Statistika")
        self.assertEqual(self.post({"Kurslar": {"parent": stat.pk}}).status_code, 200)     # ichida bandi bor
        kurs.refresh_from_db()
        self.assertIsNone(kurs.parent)

    def test_deleting_parent_keeps_children(self):
        kurs = NavItem.objects.get(label="Kurslar")
        self.post({"Forum": {"parent": kurs.pk}})
        self.post({"Forum": {"label": "Savollar"}}, delete=["Kurslar"])
        self.assertFalse(NavItem.objects.filter(label="Kurslar").exists())
        self.assertIsNone(NavItem.objects.get(label="Savollar").parent)

    def test_item_without_destination_hidden_until_it_has_children(self):
        self.post(new=[{"label": "Boshqalar"}])
        self.assertNotIn("Boşqalar", self.header(self.s1))
        self.assertContains(self.client.get(reverse("design:menu")), "heç qayerga olib bormaydi")
        self.post({"Forum": {"parent": NavItem.objects.get(label="Boshqalar").pk}})
        self.assertIn("Boşqalar", self.header(self.s1))


class TextTests(PanelTest):
    def test_keys_are_unique(self):
        self.assertEqual(len(DEFAULTS), sum(len(rows) for _, rows in TEXT_GROUPS))

    def test_change_and_reset(self):
        url = reverse("design:texts")
        self.client.post(url, {"menu.logout": "Tizimdan  chiqish", "login.title": "<b>Xush kelibsiz</b>", "login.button": "Kirish", "noma'lum": "x"})
        self.assertEqual(dict(SiteText.objects.values_list("key", "value")), {"menu.logout": "Tizimdan chiqish", "login.title": "<b>Xush kelibsiz</b>"})
        self.assertIn("Tizimdan çiqiş", self.header(self.s1))
        self.client.logout()
        for page in (reverse("accounts:login"), reverse("home")):
            self.assertContains(self.client.get(page), "&lt;b&gt;Xuş kelibsiz&lt;/b&gt;")      # HTML sifatida ishlamaydi
        self.login(self.admin)
        self.client.post(url, {"menu.logout": "", "login.title": "Tizimga kirish"})
        self.assertFalse(SiteText.objects.exists())
        self.assertIn("Çiqiş", self.header(self.s1))

    def test_login_field_labels(self):
        SiteText.objects.create(key="login.username", value="Foydalanuvchi nomi")
        self.client.logout()
        self.assertContains(self.client.get(reverse("accounts:login")), "Foydalanuvçi nomi")


class SiteWideTextTests(PanelTest):
    """Dars sahifalari yozuvlari, rol nomlari, xabar va bildirishnomalar ham «Yozuvlar» bo'limidan o'zgaradi."""

    def change(self, **values):
        for key, value in values.items():
            SiteText.objects.create(key=key.replace("__", "."), value=value)

    def test_catalog_is_sane(self):
        self.assertLess(len(DEFAULTS), settings.DATA_UPLOAD_MAX_NUMBER_FIELDS - 50)     # hamma yozuv bitta formada yuboriladi
        for key, default in DEFAULTS.items():
            self.assertTrue(len(key) <= 60 and 0 < len(default) <= 300 and default == " ".join(default.split()), key)

    def test_every_used_key_is_registered(self):
        root, used = Path(settings.BASE_DIR), set()
        for path in [*root.glob("templates/**/*.html"), *(p for app in APPS for p in (root / app).glob("**/*.py"))]:
            used |= set(re.findall(r"""(?:{% txt |(?:get|lazy)_text\()["']([\w.]+)["']""", path.read_text()))
        for path in (root / "assets/src").glob("*.js"):
            used |= {f"js.{k}" for k in re.findall(r'siteText\("(\w+)"\)', path.read_text())}
        self.assertGreater(len(used), 500)
        self.assertEqual(used - DEFAULTS.keys(), set())

    def test_role_name_changes_everywhere(self):
        self.change(role__teacher="Murabbiy", role__student="Tinglovchi")
        self.assertEqual(self.teacher.get_role_display(), "Murabbiy")
        self.assertIn("Murabbiy", self.client.get(reverse("accounts:users")).content.decode())
        self.assertEqual(dict(PanelUserForm().fields["role"].choices)["teacher"], "Murabbiy")
        message = ChatMessage.objects.create(room=ChatRoom.objects.create(user_a=self.teacher, user_b=self.admin), sender=self.teacher, body="x")
        self.assertEqual(chat.serialize(message)["sender_label"], "Murabbiy")
        self.assertIn("Murabbiy paneli", self.home(self.teacher))
        self.client.logout()
        self.assertContains(self.client.get(reverse("accounts:register")), "Tinglovçi")

    def home(self, user):
        self.login(user)
        return self.client.get(reverse("home")).content.decode()

    def test_course_page_message_and_notification(self):
        course = full_course(self.teacher).course
        self.change(course__kursga_yozilish="Qo'shilaman", course_msg__kursga_yozildingiz_avval_kirish_testini="Xush kelibsiz!",
                    notice__kursiga_yozildi="Yangi tinglovchi: {ism} <{kurs}> {boshqa}")
        self.login(self.s1)
        self.assertContains(self.client.get(course.get_absolute_url()), "Qöşilaman")
        resp = self.client.post(reverse("courses:enroll", args=[course.slug]), follow=True)
        self.assertContains(resp, "Xuş kelibsiz!")
        # noma'lum belgi xato bermaydi, o'z holicha qoladi
        self.assertEqual(Notification.objects.get(user=self.teacher).text, f"Yangi tinglovçi: {self.s1.display_name} <{course.title}> {{boshqa}}")

    def test_form_labels_and_choices(self):
        self.change(field__savol_vazni="Savol bahosi", kind__bitta_togri_javob="Yagona javob")
        course = full_course(self.teacher).course
        quiz = Quiz.objects.create(course=course, title="T", kind="module", module=course.modules.first())
        self.login(self.teacher)
        resp = self.client.get(reverse("assessments:question_create", args=[quiz.pk]))
        self.assertContains(resp, "Savol bahosi")
        self.assertContains(resp, "Yagona javob")

    def test_values_are_not_reinterpreted(self):
        """Foydalanuvchi matnidagi {kurs} kabi yozuv almashtirilmaydi."""
        self.assertEqual(get_text("notice.kursiga_yozildi", ism="{kurs}", kurs="Python"), "{kurs} «Python» kursiga yozildi.")

    def test_texts_read_once_per_request(self):
        course = full_course(self.teacher).course
        self.login(self.teacher)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(course.get_absolute_url())
        self.assertEqual(sum("design_sitetext" in q["sql"] for q in ctx.captured_queries), 1)

    def test_unlock_notice_not_repeated_after_rename(self):
        c = full_course(self.teacher)
        course, m1, m2 = c.course, c.m1, c.m2
        enroll(course, self.s1)
        text = default_text("notice.module_opened", modul=m2.title, kurs=course.title)
        Notification.objects.create(user=self.s1, text=text)
        self.change(notice__module_opened="Ochildi: {modul}")
        with patch("courses.access.CourseState.module_passed", return_value=True):
            notify_module_unlocked(self.s1, course, m1)
        self.assertEqual(Notification.objects.filter(user=self.s1).count(), 1)


class BlockPanelTests(PanelTest):
    def save(self, url, items=(), initial=0, **data):
        base = {"style": "plain", "placement": "landing", "is_active": "on", **{f: "on" for f in AUDIENCE},
                "items-TOTAL_FORMS": len(items), "items-INITIAL_FORMS": initial}
        for i, item in enumerate(items):
            base.update({f"items-{i}-{k}": v for k, v in item.items()})
        return self.client.post(url, {**base, **data})

    def test_create_faq_with_items_in_order(self):
        self.save(reverse("design:block_create", args=["faq"]), title="Savollar", items=[
            {"title": "Ikkinchi", "text": "b", "order": 2}, {"title": "Birinchi", "text": "a", "order": 1}])
        block = SiteBlock.objects.get(title="Savollar")
        self.assertEqual([i.title for i in block.items.all()], ["Birinchi", "Ikkinchi"])
        self.assertEqual(block, SiteBlock.objects.filter(placement="landing").last())      # oxiriga qo'shiladi

    def test_form_shows_only_used_fields(self):
        page = self.client.get(reverse("design:block_create", args=["faq"]))
        self.assertNotContains(page, 'name="button_url"')
        self.assertNotContains(page, "items-__prefix__-icon")
        self.assertContains(self.client.get(reverse("design:block_create", args=["features"])), "items-__prefix__-icon")

    def test_banner_always_on_top(self):
        self.save(reverse("design:block_create", args=["banner"]), title="Bugun dars yo'q", placement="landing")
        self.assertEqual(SiteBlock.objects.get(title="Bugun dars yo'q").placement, "banner")

    def test_edit_keeps_data_of_hidden_fields(self):
        block = SiteBlock.objects.get(block_type="features")
        SiteBlock.objects.filter(pk=block.pk).update(button_label="Eski")
        items = [{"id": i.pk, "title": i.title, "text": i.text, "icon": i.icon, "order": i.order} for i in block.items.all()]
        self.save(reverse("design:block_edit", args=[block.pk]), title="Yangi", items=items, initial=len(items))
        block.refresh_from_db()
        self.assertEqual((block.title, block.button_label, BlockItem.objects.filter(block=block).count()), ("Yangi", "Eski", len(items)))

    def test_period_checked(self):
        resp = self.save(reverse("design:block_create", args=["stats"]), title="X", show_from="2026-12-02T10:00", show_until="2026-12-01T10:00")
        self.assertContains(resp, "Tugaş vaqti")

    def test_move_toggle_delete(self):
        first, second = SiteBlock.objects.filter(placement="landing")[:2]
        act = lambda b, a: self.client.post(reverse("design:block_action", args=[b.pk, a]))
        act(first, "up")
        act(second, "up")
        self.assertEqual(SiteBlock.objects.filter(placement="landing").first(), second)
        act(second, "toggle")
        second.refresh_from_db()
        self.assertFalse(second.is_active)
        act(second, "delete")
        self.assertFalse(SiteBlock.objects.filter(pk=second.pk).exists())
        self.assertEqual(self.client.get(reverse("design:block_action", args=[first.pk, "delete"])).status_code, 405)


class ThemePanelTests(PanelTest):
    def test_color_reaches_site_and_advanced_admin(self):
        for color, rgb in (("#e11d48", "225, 29, 72"), ("#0f766e", "15, 118, 110")):
            self.client.post(reverse("accounts:design_center"), {"site_name": "Akademiya", "primary_color": color, "default_mode": "auto"})
            self.assertEqual(SiteTheme.get().primary_color, color)
            page = self.client.get(reverse("admin:index"))
            self.assertContains(page, "Akademiya")
            self.assertContains(page, rgb)


class UserPanelTests(PanelTest):
    def data(self, **kw):
        return {"role": "student", "username": "yangi", "first_name": "Ali", "last_name": "Valiyev", "email": "a@b.uz", "phone": "", "new_password": "", **kw}

    def test_create(self):
        url = reverse("accounts:user_create")
        self.assertEqual(self.client.post(url, self.data()).status_code, 200)               # parol shart
        self.assertEqual(self.client.post(url, self.data(new_password="123")).status_code, 200)
        self.assertRedirects(self.client.post(url, self.data(role="teacher", new_password="Str0ng-pass-77")), reverse("accounts:users"))
        user = authenticate(username="yangi", password="Str0ng-pass-77")
        self.assertEqual((user.role, user.approval_status), ("teacher", "approved"))

    def test_edit_keeps_password_and_demotes_admin(self):
        other = mk_user("boss2", "admin")
        old = other.password
        self.client.post(reverse("accounts:user_edit", args=[other.pk]), self.data(username="boss2", role="teacher"))
        other.refresh_from_db()
        self.assertEqual((other.role, other.is_superuser, other.is_staff, other.password), ("teacher", False, False, old))

    def test_admin_cannot_demote_self_and_stays_logged_in(self):
        self.client.post(reverse("accounts:user_edit", args=[self.admin.pk]), self.data(username="boss", new_password="Str0ng-pass-77"))
        self.admin.refresh_from_db()
        self.assertEqual((self.admin.role, self.admin.first_name), ("admin", "Ali"))
        self.assertEqual(self.client.get(reverse("accounts:users")).status_code, 200)

    def test_search_and_pages(self):
        User.objects.bulk_create([User(username=f"u{i}", first_name="Ali" if i == 7 else "Vali", last_name="Karimov") for i in range(40)])
        page = self.client.get(reverse("accounts:users"), {"q": "ali karimov", "rol": "student"}).context["page"]
        self.assertEqual(page.paginator.count, 40)
        page = self.client.get(reverse("accounts:users"), {"q": "u7 karimov"}).context["page"]
        self.assertEqual([u.username for u in page], ["u7"])
        self.assertEqual(len(self.client.get(reverse("accounts:users"), {"sahifa": 2, "q": "karimov"}).context["page"].object_list), 10)

    def test_old_filter_links_still_work(self):
        self.assertRedirects(self.client.get(reverse("accounts:admin_panel") + "?holat=pending"), reverse("accounts:users") + "?holat=pending")

    def test_action_next_is_limited_to_own_site(self):
        url = reverse("accounts:user_action", args=[self.s1.pk, "block"])
        self.assertEqual(self.client.post(url, {"next": "https://evil.com/"})["Location"], reverse("accounts:users"))
        self.assertEqual(self.client.post(url, {"next": "/boshqaruv/"})["Location"], "/boshqaruv/")
