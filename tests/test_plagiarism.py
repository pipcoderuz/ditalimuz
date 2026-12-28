"""Plagiat: solishtirish, yoqish-o'chirish, juftlik va guruh sahifalari."""
import io
import zipfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse

from accounts.models import PlatformSettings
from assessments import plagiarism
from assessments.models import Assignment, OpenAnswer, OpenQuestion, PlagiarismFlag, Submission, WorkFingerprint
from assessments.similarity import CODE, TEXT, Print, build_parts, compare, find_blocks, pair_blocks, rows_of
from community import chat
from community.models import ChatMessage, Notification
from courses.models import TopicFile

from .helpers import BaseTest, enroll, full_course, make_zip, mk_assignment, mk_user, pass_pretest
from .test_assessments import CODE_A, CODE_A_RENAMED, CODE_B

TEXT_A = ("Rekursiya — bu funksiyaning o'zini o'zi chaqirishi. Har bir rekursiv funksiyada to'xtash sharti bo'lishi kerak, "
          "aks holda dastur cheksiz davom etadi va xotira tugaydi.")
TEXT_A_NEW = "Rekursiya bu funksiyaning özini özi çaqirişi. Har bir rekursiv funksiyada töxtaş şarti bölişi kerak, aks holda dastur cheksiz davom etadi."
TEXT_B = ("Funksiya ichida shu funksiyaning yana chaqirilishiga misol sifatida faktorialni olamiz: n birga teng bo'lganda hisoblash tugaydi, "
          "qolgan hollarda n ni kichikroq qiymat natijasiga ko'paytiramiz.")


def prints(*texts, kind=CODE, skip=frozenset()):
    return [Print(rows_of(build_parts([("a", t, kind)])), skip) for t in texts]


def docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", f"<w:document><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:document>")
    return buf.getvalue()


class SimilarityTests(SimpleTestCase):
    def test_renamed_code_is_the_same(self):
        self.assertEqual(compare(*prints(CODE_A, CODE_A_RENAMED)), (100, 100))

    def test_independent_code(self):
        self.assertLess(max(compare(*prints(CODE_A, CODE_B))), 30)

    def test_comments_do_not_hide_copying(self):
        self.assertEqual(compare(*prints(CODE_A, CODE_A.replace(":\n", ":  # izoh\n"))), (100, 100))

    def test_text_in_old_and_new_alphabet(self):
        a, b = compare(*prints(TEXT_A, TEXT_A_NEW, kind=TEXT))
        self.assertGreater(b, 95)
        self.assertGreater(a, 80)
        self.assertLess(max(compare(*prints(TEXT_A, TEXT_B, kind=TEXT))), 15)

    def test_copied_part_of_longer_work(self):
        a, b = compare(*prints(CODE_A, CODE_B + CODE_A))
        self.assertEqual(a, 100)
        self.assertLess(b, 90)

    def test_marked_places_equal_the_percent(self):
        skip = frozenset(build_parts([("", CODE_A[:300], CODE)])[0].grams)
        for hidden in (frozenset(), skip):
            left, right = (build_parts([("a", t, CODE)]) for t in (CODE_B + CODE_A, CODE_A_RENAMED[:700]))
            mine, other = Print(rows_of(left), hidden), Print(rows_of(right), hidden)
            marked = sum(b.end - b.start for b in find_blocks(left, right, hidden))
            self.assertGreater(marked, 0)
            self.assertEqual(round(100 * marked / mine.total, 1), mine.share_in(other))

    def test_same_places_have_the_same_color(self):
        """deposit va withdraw tuzilmasi deyarli bir xil: har biri o'ziga juftlanishi kerak."""
        changed = CODE_A.replace('("deposit", amount))', '("kirim", amount))\n        print("yangi", amount, "balans", self.balance)')
        left, right = (build_parts([("a", t, CODE)]) for t in (CODE_A, changed))
        sides = pair_blocks(left, right)
        for (mine, other), blocks in zip(((left, right), (right, left)), sides):
            self.assertEqual({(b.part, t) for b in blocks for t in range(b.start, b.end)},
                             {(b.part, t) for b in find_blocks(mine, other) for t in range(b.start, b.end)})
        colors = [{parts[0].raw(t): b.color for b in blocks for t in range(b.start, b.end)} for parts, blocks in zip((left, right), sides)]
        for name in ("deposit", "withdraw", "report"):
            self.assertEqual(colors[0][name], colors[1][name])
        self.assertNotEqual(colors[0]["deposit"], colors[0]["withdraw"])

    def test_task_text_is_not_counted(self):
        skip = frozenset(build_parts([("", CODE_A, CODE)])[0].grams)
        a, b = prints(CODE_A, CODE_A, skip=skip)
        self.assertFalse(a.comparable)
        self.assertEqual(compare(a, b), (0, 0))

    def test_big_work_is_cut(self):
        parts = build_parts([("a", CODE_A * 300, CODE), ("b", CODE_B, CODE)])
        self.assertEqual((len(parts), len(parts[0].tokens)), (1, 12000))


class PlagiarismBase(BaseTest):
    def setUp(self):
        self.teacher = mk_user("t1", "teacher")
        self.ctx = full_course(self.teacher)
        self.course, self.topic = self.ctx.course, self.ctx.t1
        self.students = [mk_user(f"s{n}") for n in range(1, 5)]
        self.s1, self.s2, self.s3, self.s4 = self.students
        for s in self.students:
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
        self.a = mk_assignment(self.course, kind="topic", topic=self.topic, check_plagiarism=True)
        self.q = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="Rekursiya nima?", check_plagiarism=True)
        PlatformSettings.get()

    def send(self, student, body="", item=None, files=(), code=False):
        item = item or self.a
        room = chat.item_room("assignment" if isinstance(item, Assignment) else "question", item, student)
        return chat.send_message(room, student, body, files=files, is_code=code)

    def list(self, **params):
        self.login(self.teacher)
        return self.client.get(reverse("assessments:plagiarism_list"), params)


class CheckTests(PlagiarismBase):
    def test_off_by_default(self):
        a = mk_assignment(self.course, kind="topic", topic=self.topic)
        q = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="?")
        self.assertFalse(a.check_plagiarism or q.check_plagiarism)
        for s in (self.s1, self.s2):
            self.send(s, CODE_A, a, code=True)
            self.send(s, TEXT_A, q)
        self.assertEqual((PlagiarismFlag.objects.count(), WorkFingerprint.objects.count()), (0, 0))

    def test_code_and_notification(self):
        self.send(self.s1, CODE_A, code=True)
        self.send(self.s2, CODE_A_RENAMED, code=True)
        flag = PlagiarismFlag.objects.get()
        self.assertEqual((flag.score, flag.item, {w.student for w in flag.works}), (100, self.a, {self.s1, self.s2}))
        note = Notification.objects.get(user=self.teacher, text__startswith="Plagiat")
        self.assertIn("100%", note.text)
        self.assertEqual(self.client.get(note.url).status_code, 302)      # kirmagan odam
        self.login(self.teacher)
        self.assertContains(self.client.get(note.url, follow=True), "S1 Test ⇄ S2 Test")

    def test_open_question_answers(self):
        self.send(self.s1, TEXT_A, self.q)
        self.send(self.s2, TEXT_A_NEW, self.q)
        self.send(self.s3, TEXT_B, self.q)
        flag = PlagiarismFlag.objects.get()
        self.assertEqual((flag.item, flag.submission_a, {w.student for w in flag.works}), (self.q, None, {self.s1, self.s2}))

    def test_word_file_against_text(self):
        self.send(self.s1, TEXT_A, self.q)
        self.send(self.s2, item=self.q, files=[SimpleUploadedFile("javob.docx", docx(TEXT_A))])
        self.assertEqual(PlagiarismFlag.objects.get().score, 100)

    def test_same_unreadable_file(self):
        for s in (self.s1, self.s2):
            self.send(s, files=[SimpleUploadedFile("ish.pdf", b"%PDF-1.4 bir xil")])
        self.send(self.s3, files=[SimpleUploadedFile("ish.pdf", b"%PDF-1.4 boshqa")])
        flag = PlagiarismFlag.objects.get()
        self.assertEqual((flag.score, flag.details["file"]), (100, "ish.pdf"))
        self.login(self.teacher)
        self.assertContains(self.client.get(plagiarism.pair_url(*flag.works)), "aynan bir xil fayl")

    def test_file_given_by_teacher_is_not_copying(self):
        TopicFile.objects.create(topic=self.topic, file=SimpleUploadedFile("shart.pdf", b"%PDF-1.4 shart"))
        for s in (self.s1, self.s2):
            self.send(s, files=[SimpleUploadedFile("shart.pdf", b"%PDF-1.4 shart")])
        self.assertFalse(PlagiarismFlag.objects.exists())

    def test_same_repository(self):
        self.send(self.s1, "https://github.com/ali/Loyiha")
        self.send(self.s2, "mana https://github.com/ali/loyiha.git")
        self.assertEqual(PlagiarismFlag.objects.get().details["repo"], "ali/loyiha")

    def test_short_work_and_own_resubmission(self):
        for s in (self.s1, self.s2):
            self.send(s, "print(1)", code=True)
        self.assertEqual(WorkFingerprint.objects.filter(comparable=False).count(), 2)
        Submission.objects.create(assignment=self.a, student=self.s3, method="chat", status="graded", passed=False, comment=f"<pre>{CODE_A}</pre>")
        self.send(self.s3, CODE_A, code=True)
        self.assertFalse(PlagiarismFlag.objects.exists())

    def test_task_description_is_ignored(self):
        self.a.description = f"<p>Shu sinfni to'ldiring:</p><pre><code>{CODE_A}</code></pre>"
        self.a.save()
        for s in (self.s1, self.s2):
            self.send(s, CODE_A, code=True)
        self.assertFalse(PlagiarismFlag.objects.exists())

    def test_threshold(self):
        PlatformSettings.objects.update(plagiarism_threshold=99)
        self.send(self.s1, CODE_A, code=True)
        self.send(self.s2, CODE_A.replace("self.history = []", "pass").replace("return self.balance", "print('tamom', 1, 2, 3)"), code=True)
        self.assertFalse(PlagiarismFlag.objects.exists())

    def test_changed_answer_clears_or_reopens(self):
        self.send(self.s1, TEXT_A, self.q)
        self.send(self.s2, TEXT_A, self.q)
        flag = PlagiarismFlag.objects.get()
        answer = OpenAnswer.objects.get(student=self.s2)
        PlagiarismFlag.objects.update(status="dismissed", score=75)
        plagiarism.check_work(answer)
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.score), ("open", 100))
        OpenAnswer.objects.filter(pk=answer.pk).update(text=TEXT_B)
        plagiarism.check_work(OpenAnswer.objects.get(pk=answer.pk))
        self.assertFalse(PlagiarismFlag.objects.exists())

    def test_error_does_not_lose_the_work(self):
        with patch("assessments.plagiarism.work_parts", side_effect=ValueError), self.assertLogs("assessments.plagiarism", "ERROR"):
            self.send(self.s1, CODE_A, code=True)
        self.assertEqual((Submission.objects.count(), ChatMessage.objects.count()), (1, 1))

    def test_locked_zip_is_unreadable_not_an_error(self):
        data = bytearray(make_zip({"main.py": CODE_A}))
        for sign, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):      # «parolli» belgisi
            data[data.index(sign) + at] |= 1
        self.send(self.s1, files=[SimpleUploadedFile("ish.zip", bytes(data))])
        self.assertEqual(Submission.objects.count(), 1)


class PageTests(PlagiarismBase):
    def make_group(self):
        self.send(self.s1, CODE_A, code=True)
        self.send(self.s2, CODE_A_RENAMED, code=True)
        self.send(self.s3, CODE_A + CODE_B, code=True)
        self.send(self.s4, CODE_B.replace("guess", "taxmin") + "\nprint('men ozim', 1, 2, 3, [4, 5], {6: 7})\n" * 9, code=True)

    def test_pair_page_marks_both_sides(self):
        self.send(self.s2, CODE_A_RENAMED, code=True)
        self.send(self.s1, CODE_A + "\n# <script>alert(1)</script>\n", code=True)
        self.login(self.teacher)
        page = self.client.get(reverse("assessments:plagiarism_pair", args=["topshiriq", self.a.pk, self.s1.pk, self.s2.pk]))
        self.assertEqual([s["student"] for s in page.context["sides"]], [self.s2, self.s1])        # oldin yuborgani chapda
        self.assertContains(page, '<mark id="a-0"')
        self.assertContains(page, '<mark id="b-0"')
        self.assertContains(page, "<u>Hisob</u>")
        self.assertContains(page, "<u>BankAccount</u>")
        self.assertNotContains(page, "<script>alert(1)")

    def test_group_of_three(self):
        self.make_group()
        groups = self.list().context["groups"]
        self.assertEqual([len(g.works) for g in groups], [3])
        page = self.client.get(groups[0].url)
        self.assertEqual((page.context["base"].student, len(page.context["others"])), (self.s1, 2))
        self.assertContains(page, f'data-who="{self.s2.pk} {self.s3.pk}"')
        self.assertContains(page, "heat-3")
        page = self.client.get(groups[0].url, {"asos": self.s3.pk})
        self.assertEqual(page.context["base"].student, self.s3)

    def test_one_notice_for_several_matches(self):
        self.make_group()
        notes = Notification.objects.filter(user=self.teacher, text__startswith="Plagiat")
        self.assertEqual(notes.count(), 2)
        self.assertTrue(notes.filter(text__contains="yana 2 ta").exists())

    def test_decision_for_group_and_pair(self):
        self.make_group()
        group = self.list().context["groups"][0]
        url = reverse("assessments:plagiarism_update", args=[group.flag.pk])
        self.client.post(url, {"status": "confirmed", "hammasi": "1"})
        self.assertEqual(set(PlagiarismFlag.objects.values_list("status", flat=True)), {"confirmed"})
        self.assertEqual(len(self.list(holat="confirmed").context["groups"]), 1)
        self.client.post(url, {"status": "dismissed"})
        self.assertEqual(PlagiarismFlag.objects.filter(status="dismissed").count(), 1)

    def test_filter_by_task_and_dashboard_count(self):
        self.make_group()
        self.assertEqual(len(self.list(ish=f"savol-{self.a.pk}").context["groups"]), 0)
        self.assertEqual(len(self.list(ish=f"topshiriq-{self.a.pk}").context["groups"]), 1)
        self.assertEqual(self.client.get(reverse("home")).context["open_flags"], 1)

    def test_notes_on_grading_pages(self):
        self.send(self.s1, CODE_A, code=True)
        self.send(self.s2, CODE_A, code=True)
        self.send(self.s1, TEXT_A, self.q)
        self.send(self.s2, TEXT_A, self.q)
        sub = Submission.objects.get(student=self.s1)
        self.login(self.teacher)
        for url in (sub.get_absolute_url(), reverse("assessments:open_question_answers", args=[self.q.pk]),
                    reverse("courses:task_review", args=["assignment", self.a.pk, self.s1.pk]),
                    reverse("courses:task_review", args=["question", self.q.pk, self.s1.pk])):
            self.assertContains(self.client.get(url), "Öxşaş iş")
        self.login(self.s1)
        self.assertNotContains(self.client.get(sub.get_absolute_url()), "Plagiat")

    def test_strangers_have_no_access(self):
        self.send(self.s1, CODE_A, code=True)
        self.send(self.s2, CODE_A, code=True)
        flag = PlagiarismFlag.objects.get()
        pages = [plagiarism.pair_url(*flag.works), reverse("assessments:plagiarism_group", args=[flag.pk]), reverse("assessments:plagiarism_open", args=[flag.pk])]
        for user in (mk_user("t2", "teacher"), self.s1):
            self.login(user)
            for url in pages:
                self.assertEqual(self.client.get(url).status_code, 403, url)
            self.assertEqual(self.client.post(reverse("assessments:plagiarism_update", args=[flag.pk]), {"status": "dismissed"}).status_code, 403)
        for name in ("plagiarism_list", "plagiarism_settings"):
            self.assertEqual(self.client.get(reverse(f"assessments:{name}")).status_code, 403)
        self.login(self.teacher)
        self.assertEqual(self.client.get(pages[0].replace("topshiriq", "test")).status_code, 404)

    def test_pages_in_russian(self):
        self.make_group()
        group = self.list().context["groups"][0]
        self.client.post(reverse("design:set_language"), {"til": "ru", "next": "/"})
        self.assertContains(self.client.get(group.url), "Похожи работы 3 студентов")


class SettingsTests(PlagiarismBase):
    def save(self, *keys, course=None):
        self.login(self.teacher)
        return self.client.post(reverse("assessments:plagiarism_settings"), {"kurs": (course or self.course).slug, "ish": keys}, follow=True)

    def test_turning_on_checks_sent_works(self):
        Assignment.objects.update(check_plagiarism=False)
        self.a.refresh_from_db()
        for s in (self.s1, self.s2):
            self.send(s, CODE_A, code=True)
        self.assertFalse(PlagiarismFlag.objects.exists())
        page = self.save(f"topshiriq-{self.a.pk}", f"topshiriq-{self.ctx.final.pk}")
        self.assertContains(page, "öxşaş juftliklar: 1 ta")
        self.assertEqual(set(Assignment.objects.filter(check_plagiarism=True)), {self.a, self.ctx.final})
        self.q.refresh_from_db()
        self.assertFalse(self.q.check_plagiarism)
        self.assertEqual(PlagiarismFlag.objects.count(), 1)
        self.save()
        self.assertEqual(PlagiarismFlag.objects.count(), 1)                # topilgani saqlanadi

    def test_other_courses_are_untouched(self):
        other = full_course(mk_user("t2", "teacher"), slug="boshqa")
        self.save(f"topshiriq-{other.a1.pk}", course=other.course)
        other.a1.refresh_from_db()
        self.assertFalse(other.a1.check_plagiarism)

    def test_turning_on_in_the_question_form(self):
        OpenQuestion.objects.update(check_plagiarism=False)
        self.q.refresh_from_db()
        for s in (self.s1, self.s2):
            self.send(s, TEXT_A, self.q)
        self.login(self.teacher)
        url = reverse("assessments:open_question_edit", args=[self.q.pk])
        self.assertContains(self.client.get(url), "Plagiatga tekşiriş")
        self.client.post(url, {"text": "Rekursiya nima?", "pass_score": 6, "required": "on", "check_plagiarism": "on"})
        self.assertEqual(PlagiarismFlag.objects.count(), 1)

    def test_unread_works_are_reported(self):
        self.send(self.s1, files=[SimpleUploadedFile("ish.pdf", b"%PDF-1.4")])
        self.login(self.teacher)
        self.assertContains(self.client.get(reverse("assessments:plagiarism_settings")), "1 ta işni soliştirib")
