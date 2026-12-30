"""Yopiq kurs, taklif havolasi, talabalarni fayldan qo'shish va kurs e'lonlari."""
import io
import json
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook

from accounts.models import User
from community.models import Notification, Thread
from courses import roster
from courses.duplicate import duplicate_course
from courses.models import Announcement, Course, CourseInvite, Enrollment, StudentGroup
from telegram.models import TelegramLink, TelegramMessage

from .helpers import BaseTest, enroll, full_course, mk_user, open_forum


class Base(BaseTest):
    def setUp(self):
        self.teacher, self.co, self.stranger = (mk_user(n, "teacher") for n in ("main", "co", "stranger"))
        self.admin, self.member, self.other = mk_user("boss", "admin"), mk_user("member"), mk_user("other")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course
        self.course.title = "Maxfiy dastur"
        self.course.save()
        self.course.co_teachers.set([self.co])
        self.a, self.b = (StudentGroup.objects.create(course=self.course, name=n) for n in ("A", "B"))
        enroll(self.course, self.member)

    def url(self, name, *args):
        return reverse(f"courses:{name}", args=[self.course.slug, *args])

    def close(self):
        self.course.invite_only = True
        self.course.save()

    def row(self, student):
        return Enrollment.objects.filter(course=self.course, student=student).first()


class ClosedCourseTests(Base):
    def test_hidden_from_strangers_everywhere(self):
        self.course.trial_topic = self.ctx.t1
        self.close()
        page, lesson = self.course.get_absolute_url(), self.ctx.t1.get_absolute_url()
        self.assertNotContains(self.client.get(reverse("courses:course_list")), page)
        self.assertNotContains(self.client.get("/sitemap.xml"), page)
        self.assertNotContains(self.client.get("/sitemap.xml"), lesson)
        for url in (page, lesson):                                          # mehmon kiradi, keyin a'zo bo'lsa ochiladi
            self.assertRedirects(self.client.get(url), f"{reverse('accounts:login')}?next={url}")
        self.assertEqual(self.client.get(self.url("share_picture")).status_code, 404)
        for user in (self.other, self.stranger):
            self.login(user)
            self.assertNotContains(self.client.get(reverse("courses:course_list")), page)
            self.assertNotContains(self.client.get(reverse("home")), page)
            for url in (page, lesson):
                self.assertNotContains(self.client.get(url), self.course.title, status_code=403)

    def test_members_and_teachers_see_it(self):
        self.close()
        for user in (self.member, self.teacher, self.co, self.admin):
            self.login(user)
            self.assertContains(self.client.get(reverse("courses:course_list")), "Faqat taklif bilan")
            self.assertEqual(self.client.get(self.course.get_absolute_url()).status_code, 200)

    def test_nobody_enrolls_without_invite(self):
        self.close()
        self.login(self.other)
        self.client.post(self.url("enroll"))
        self.assertIsNone(self.row(self.other))
        self.row(self.member).set_access("removed", reason="x")
        self.login(self.member)
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), self.url("enroll"))
        self.client.post(self.url("enroll"))
        self.assertFalse(self.row(self.member).is_open)

    def test_can_view_equals_visible_to(self):
        self.course.chat_responders.set([self.stranger])
        users = [self.teacher, self.co, self.stranger, self.admin, self.member, self.other]
        for published, closed in ((True, False), (True, True), (False, False), (False, True)):
            Course.objects.filter(pk=self.course.pk).update(is_published=published, invite_only=closed)
            self.course.refresh_from_db()
            seen = [u.username for u in users if self.course.can_view(u)]
            self.assertEqual(seen, [u.username for u in users if Course.objects.visible_to(u).exists()])
            self.assertEqual(seen, ["main", "co", "stranger", "boss", "member", "other"] if published and not closed
                             else ["main", "co", "stranger", "boss", "member"] if published else ["main", "co", "boss"])

    def test_forum_threads_are_hidden(self):
        open_forum()
        self.close()
        thread = Thread.objects.create(course=self.course, author=self.member, title="Yopiq savol", body="x")
        self.login(self.other)
        self.assertNotContains(self.client.get(reverse("community:thread_list")), "Yopiq savol")
        self.assertEqual(self.client.get(thread.get_absolute_url()).status_code, 404)
        self.login(self.member)
        self.assertEqual(self.client.get(thread.get_absolute_url()).status_code, 200)

    def test_switch_and_course_form(self):
        self.login(self.co)
        self.assertEqual(self.client.post(self.url("invite_only"), {"holat": "yopiq"}).status_code, 403)
        self.login(self.teacher)
        self.client.post(self.url("invite_only"), {"holat": "yopiq"})
        self.course.refresh_from_db()
        self.assertTrue(self.course.invite_only)
        self.client.post(self.url("course_edit"), {"title": "Kurs", "description": "d", "is_published": "on"})
        self.course.refresh_from_db()
        self.assertFalse(self.course.invite_only)
        self.client.post(reverse("courses:course_create"), {"title": "Yopiq", "description": "d", "is_published": "on", "invite_only": "on", "achievements": "off"})
        self.assertTrue(Course.objects.get(title="Yopiq").invite_only)

    def test_copy_stays_closed_without_links(self):
        self.close()
        CourseInvite.objects.create(course=self.course)
        copy = duplicate_course(self.course, slug="nusxa")
        self.assertEqual((copy.invite_only, copy.invites.count()), (True, 0))


class InviteLinkTests(Base):
    def setUp(self):
        super().setUp()
        self.close()

    def invite(self, group=None):
        return CourseInvite.objects.create(course=self.course, group=group)

    def join(self, user, invite):
        self.login(user)
        return self.client.post(invite.get_absolute_url())

    def test_create_replace_delete(self):
        self.login(self.teacher)
        act = lambda amal, guruh="": self.client.post(self.url("invite_action"), {"amal": amal, "guruh": guruh})
        for guruh in ("", self.a.pk):
            act("ochish", guruh)
            act("ochish", guruh)                                            # ikki marta bosilgani yangi havola ochmaydi
        self.assertEqual(self.course.invites.count(), 2)
        invite = self.course.invites.get(group=self.a)
        page = self.client.get(self.url("invites"))
        self.assertContains(page, f"http://testserver{invite.get_absolute_url()}")
        self.assertContains(page, 'class="segno"', count=2)
        old = invite.token
        act("yangilash", self.a.pk)
        self.assertEqual(self.client.get(reverse("courses:join", args=[old])).status_code, 404)
        act("ochirish", self.a.pk)
        self.assertEqual([i.group for i in self.course.invites.all()], [None])
        other = StudentGroup.objects.create(course=full_course(self.teacher, slug="k2").course, name="C")
        self.assertEqual(act("ochish", other.pk).status_code, 404)

    def test_only_owner_opens_the_page(self):
        for user in (self.co, self.stranger, self.member):
            self.login(user)
            self.assertEqual(self.client.get(self.url("invites")).status_code, 403)
            self.assertEqual(self.client.post(self.url("invite_action"), {"amal": "ochish"}).status_code, 403)
            self.assertEqual(self.client.post(self.url("roster_add"), {"royxat": "[]"}).status_code, 403)

    def test_guest_comes_back_after_registration(self):
        url = self.invite(self.a).get_absolute_url()
        page = self.client.get(url)
        self.assertContains(page, self.course.title)
        self.assertContains(page, f"{reverse('accounts:register')}?next={url}")
        self.assertEqual(page["X-Robots-Tag"], "noindex")
        self.assertEqual(Enrollment.objects.count(), 1)
        resp = self.client.post(f"{reverse('accounts:register')}?next={url}", {
            "role": "student", "username": "yangi", "first_name": "Yangi", "last_name": "T", "email": "y@t.uz", "password1": "pw12345!xYz", "password2": "pw12345!xYz"})
        self.assertRedirects(resp, url)
        self.client.post(url)
        self.assertEqual(self.row(User.objects.get(username="yangi")).group, self.a)

    def test_join_goes_to_group_and_opening_changes_nothing(self):
        invite = self.invite(self.a)
        self.login(self.other)
        self.assertEqual(self.client.get(invite.get_absolute_url()).status_code, 200)
        self.assertIsNone(self.row(self.other))
        self.assertRedirects(self.client.post(invite.get_absolute_url()), self.url("learn"), fetch_redirect_response=False)
        self.assertEqual(self.row(self.other).group, self.a)
        self.assertTrue(Notification.objects.filter(user=self.teacher).exists())

    def test_member_gets_group_once(self):
        self.join(self.member, self.invite(self.a))
        self.assertEqual(self.row(self.member).group, self.a)
        self.join(self.member, self.invite(self.b))                         # guruhni o'zi almashtira olmaydi
        self.assertEqual(self.row(self.member).group, self.a)

    def test_removed_returns_blocked_does_not(self):
        invite, row = self.invite(self.b), self.row(self.member)
        row.set_access("removed", reason="x")
        self.join(self.member, invite)
        self.assertEqual((self.row(self.member).access, self.row(self.member).group), ("open", self.b))
        self.row(self.member).set_access("blocked", reason="x")
        self.join(self.member, invite)
        self.assertEqual(self.row(self.member).access, "blocked")

    def test_draft_ended_and_teacher(self):
        invite = self.invite()
        self.join(self.teacher, invite)
        self.assertIsNone(self.row(self.teacher))
        Course.objects.filter(pk=self.course.pk).update(is_published=False)
        self.assertNotContains(self.join(self.other, invite), self.course.title)
        Course.objects.filter(pk=self.course.pk).update(is_published=True, end_date=timezone.localdate() - timedelta(days=1), start_date=None)
        self.join(self.other, invite)
        self.assertIsNone(self.row(self.other))

    def test_link_dies_with_group(self):
        url = self.invite(self.a).get_absolute_url()
        self.a.delete()
        self.assertEqual(self.client.get(url).status_code, 404)


def xlsx(*rows):
    book, out = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(out)
    return SimpleUploadedFile("talabalar.xlsx", out.getvalue())


class RosterTests(Base):
    def upload(self, f, **data):
        self.login(self.teacher)
        return self.client.post(self.url("roster_check"), {"file": f, **data})

    def confirm(self, page):
        return self.client.post(self.url("roster_add"), {"royxat": page.context["data"], "guruh": page.context["group"].pk if page.context["group"] else ""})

    def states(self, page):
        return [r["state"] for r in page.context["rows"]]

    def test_whole_way(self):
        gone, blocked = mk_user("gone"), mk_user("blocked")
        enroll(self.course, gone).set_access("removed", reason="x")
        enroll(self.course, blocked).set_access("blocked", reason="x")
        page = self.upload(xlsx(
            ["9-sinf ro'yxati"], ["№", "Familiya", "Ism", "E-mail", "Login", "Guruh"],
            [1, "Karimova", "Malika", "malika@t.uz", None, "Yangi guruh"], [2, "Boshqa", "Odam", "OTHER@t.uz", None, "a"], [3, None, None, None, "gone", None],
            [4, None, None, None, "blocked", None], [5, None, None, None, "member", "B"], [6, "Main", "T", None, "main", None], [7, "Karimova", "M", "malika@t.uz", None, None],
            [8, "Xato", "Email", "yozuv", None, None], [None, None, None, None, None, None], [9, None, None, "nom@t.uz", None, None]), group=self.b.pk)
        self.assertEqual(self.states(page), ["new", "existing", "returned", "error", "moved", "error", "error", "error", "error"])
        self.assertEqual([r["n"] for r in page.context["rows"]][:2], [3, 4])
        self.assertEqual((User.objects.filter(email="malika@t.uz").exists(), self.row(self.other)), (False, None))      # ko'rib chiqish hech narsani o'zgartirmaydi

        done = self.confirm(page)
        malika = User.objects.get(email="malika@t.uz")
        self.assertEqual((malika.username, malika.role, malika.is_staff, self.row(malika).group.name), ("malika.karimova", "student", False, "Yangi guruh"))
        self.assertEqual([self.row(u).group for u in (self.other, gone, self.member)], [self.a, self.b, self.b])
        self.assertEqual((self.row(gone).access, self.row(blocked).access), ("open", "blocked"))
        self.assertIsNone(self.row(self.teacher))
        password = done.context["fresh"][0]["password"]
        self.assertContains(done, password)
        self.assertIn("no-store", done["Cache-Control"])
        self.client.logout()
        self.assertTrue(self.client.login(username="malika.karimova", password=password))
        self.assertTrue(Notification.objects.filter(user=self.other).exists())
        self.assertFalse(Notification.objects.filter(user=self.member).exists())                                          # kursda edi

        book = load_workbook(io.BytesIO(roster.passwords(done.context["fresh"])))
        self.assertEqual([c.value for c in book.active[2]], ["Karimova", "Malika", "malika.karimova", password, "Yangi guruh"])

        again = self.upload(xlsx(["Familiya", "Ism", "Email"], ["Karimova", "Malika", "malika@t.uz"]))
        self.assertEqual(self.states(again), ["already"])

    def test_names_only(self):
        rows = (["F.I.Sh."], ["Valiyev Ali Vali o'g'li"], ["G'aniyeva Sho'ira"], ["Валиев Али"], ["Valiyev Ali"])
        page = self.upload(xlsx(*rows))
        self.assertEqual(self.states(page), ["new", "new", "new", "error"])
        self.confirm(page)
        self.assertEqual(set(User.objects.exclude(first_name__endswith="Test").filter(email="").values_list("username", flat=True)),
                         {"ali.valiyev", "shoira.ganiyeva", "ali.valiev"})
        n = User.objects.count()
        self.confirm(self.upload(xlsx(*rows)))                              # fayl qayta yuklansa, ikkinchi hisob ochilmaydi
        self.confirm(page)                                                  # natija sahifasi yangilansa ham
        self.assertEqual(User.objects.count(), n)

    def test_login_is_free_and_formula_is_text(self):
        mk_user("ali.valiyev")
        taken = set()
        self.assertEqual([roster.make_login("Ali", "Valiyev", taken) for _ in range(2)], ["ali.valiyev2", "ali.valiyev3"])
        self.assertEqual(roster.make_login("Şahlo", "Çoriyeva", taken), "shahlo.choriyeva")
        self.assertEqual(roster.make_login("李", "", taken), "talaba")
        data = roster.passwords([{"last": "=1+1", "first": "x", "user": self.other, "password": "p", "group_name": ""}])
        self.assertEqual(load_workbook(io.BytesIO(data)).active["A2"].data_type, "s")

    def test_csv_and_bad_files(self):
        page = self.upload(SimpleUploadedFile("t.csv", "Имя;Фамилия;Группа\nАли;Валиев;A\n".encode("cp1251")))
        self.assertEqual((self.states(page), page.context["rows"][0]["group_name"]), (["new"], "A"))
        for f in (SimpleUploadedFile("t.xlsx", b"x"), SimpleUploadedFile("t.pdf", b"x"), xlsx(["a", "b"], ["c", "d"]), xlsx(["Ism"]),
                  xlsx(["Ism"], *([f"T{n}"] for n in range(roster.MAX_ROWS + 1)))):
            resp = self.upload(f)
            self.assertEqual((resp.status_code, bool(resp.context["form"].errors["file"])), (400, True))
        self.assertEqual(self.client.get(reverse("courses:roster_sample")).status_code, 200)

    def test_tampered_list(self):
        self.login(self.teacher)
        n = User.objects.count()
        for data in ("", "{}", "[1]", '[{"n": 1}]', "[" * 5000, json.dumps([{"n": 1, "last": "x", "first": "y", "email": "z", "login": "a b", "phone": "", "group": ""}])):
            self.assertLess(self.client.post(self.url("roster_add"), {"royxat": data}).status_code, 500)
        self.assertEqual(User.objects.count(), n)

    def test_sample_is_readable(self):
        rows = roster.read(SimpleUploadedFile("n.xlsx", roster.sample()))
        self.assertEqual([r["state"] for r in roster.check(self.course, rows)], ["new"] * 3)


class AnnouncementTests(Base):
    def setUp(self):
        super().setUp()
        self.s2 = self.other
        Enrollment.objects.create(course=self.course, student=self.s2, group=self.b)
        self.course.enrollments.filter(student=self.member).update(group=self.a)

    def write(self, by, text="Ertaga dars yo'q", **data):
        self.login(by)
        return self.client.post(self.url("announcements"), {"text": text, **data})

    def told(self, user):
        return Notification.objects.filter(user=user, url__contains="#elon-").count()

    def test_whole_course(self):
        gone = mk_user("gone")
        enroll(self.course, gone).set_access("removed", reason="x")
        self.assertEqual(self.write(self.teacher).status_code, 302)
        self.assertEqual([self.told(u) for u in (self.member, self.s2, gone)], [1, 1, 0])
        for user in (self.member, self.s2, self.co):
            self.login(user)
            self.assertContains(self.client.get(self.course.get_absolute_url()), "Ertaga dars yo&#x27;q")
        self.login(gone)
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), "Ertaga dars")
        self.assertEqual(self.client.get(self.url("announcements")).status_code, 403)

    def test_stays_a_week_by_default(self):
        self.login(self.teacher)
        self.assertEqual(self.client.get(self.url("announcements")).context["form"]["until"].value(), timezone.localdate() + timedelta(days=7))

    def test_one_group(self):
        self.write(self.teacher, group=self.a.pk)
        self.assertEqual([self.told(u) for u in (self.member, self.s2)], [1, 0])
        self.login(self.s2)
        for url in (self.course.get_absolute_url(), self.url("announcements")):
            self.assertNotContains(self.client.get(url), "Ertaga dars")
        self.login(self.member)
        self.assertContains(self.client.get(self.url("announcements")), "Ertaga dars")

    def test_students_and_strangers_cannot_write(self):
        for user in (self.member, self.stranger):
            self.assertEqual(self.write(user).status_code, 403)
        self.assertFalse(Announcement.objects.exists())
        self.login(self.member)
        self.assertNotContains(self.client.get(self.url("announcements")), "<textarea")

    def test_divided_groups(self):
        self.a.teachers.set([self.co])
        self.course.groups_divided = True
        self.course.save()
        for data in ({}, {"group": self.b.pk}):
            self.assertEqual(self.write(self.co, **data).status_code, 200)            # forma xatosi
        self.assertFalse(Announcement.objects.exists())
        self.assertEqual(self.write(self.co, group=self.a.pk).status_code, 302)
        self.write(self.teacher, "B uchun", group=self.b.pk)
        self.login(self.co)
        self.assertNotContains(self.client.get(self.url("announcements")), "B uchun")

    def test_until_edit_delete(self):
        today = timezone.localdate()
        self.assertEqual(self.write(self.co, until=today - timedelta(days=1)).status_code, 200)
        self.write(self.co, until=today)
        item = Announcement.objects.get()
        self.login(self.member)
        self.assertContains(self.client.get(self.course.get_absolute_url()), "Ertaga dars")
        Announcement.objects.update(until=today - timedelta(days=1))
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), "Ertaga dars")
        self.assertContains(self.client.get(self.url("announcements")), "Ertaga dars")
        for user in (self.member, self.stranger):
            self.login(user)
            self.assertEqual(self.client.post(self.url("announcement_delete", item.pk)).status_code, 403)
        self.login(self.teacher)
        self.client.post(self.url("announcement_edit", item.pk), {"text": "Indinga dars yo'q", "until": today - timedelta(days=1)})
        item.refresh_from_db()
        self.assertEqual((item.text, bool(item.edited_at), item.author, self.told(self.member)), ("Indinga dars yo'q", True, self.co, 1))
        self.write(self.teacher, "Boshqa")
        self.login(self.co)
        self.assertEqual(self.client.post(self.url("announcement_delete", Announcement.objects.get(text="Boshqa").pk)).status_code, 403)
        self.client.post(self.url("announcement_delete", item.pk))
        self.assertEqual((Announcement.objects.count(), self.told(self.member)), (1, 1))

    def test_draft_course_tells_nobody_and_text_is_escaped(self):
        Course.objects.update(is_published=False)
        self.write(self.teacher, "<script>x</script>")
        self.assertEqual(self.told(self.member), 0)
        self.assertNotContains(self.client.get(self.url("announcements")), "<script>x")

    @override_settings(TELEGRAM_BOT_TOKEN="t")
    def test_telegram_gets_full_text(self):
        TelegramLink.objects.create(user=self.member, chat_id=5)
        text = "Uzun e'lon. " * 60
        self.write(self.teacher, text)
        self.assertIn(text.strip(), TelegramMessage.objects.get().text)
        self.login(self.teacher)
        self.client.post(self.url("announcement_delete", Announcement.objects.get().pk))
        self.assertFalse(TelegramMessage.objects.exists())
