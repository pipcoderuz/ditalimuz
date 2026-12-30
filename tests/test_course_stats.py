"""Kurs statistikasi: kim qayerda, filtrlar (jinsi bilan), kompetensiyalar o'sishi, CSV; talabaning bitta oynali statistikasi."""
import csv
import io
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from analytics import course_stats
from analytics.services import student_stats
from assessments.grading import grade_quiz
from assessments.models import Attempt, OpenAnswer, OpenQuestion, Submission
from courses.models import Course, Enrollment, StudentGroup, TopicProgress

from .helpers import PW, BaseTest, FakePost, answers, enroll, full_course, mk_quiz, mk_user, pass_pretest


class CourseStatsBase(BaseTest):
    """Bir kursda: ali — boshlamagan; vali — kirish testi 50%, T1 tugagan; guli — 1-modul mavzulari va testi tugagan, topshirig'i
    tekshirilmoqda; lola — kursni yakunlagan, 10 kundan beri kirmagan."""

    def setUp(self):
        self.now, self.teacher = timezone.now(), mk_user("ustoz", "teacher")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course
        self.ali, self.vali = mk_user("ali"), mk_user("vali", gender="male")
        self.guli, self.lola = mk_user("guli", gender="female"), mk_user("lola", gender="female")
        for s in (self.ali, self.vali, self.guli, self.lola):
            enroll(self.course, s)
        self.started(self.vali, days=9)
        self.started(self.guli, days=1)
        self.started(self.lola, days=10, status="completed", completed_at=self.now)
        for s in (self.vali, self.guli, self.lola):
            pass_pretest(self.ctx, s)
        for s, topics in ((self.vali, [self.ctx.t1]), (self.guli, [self.ctx.t1, self.ctx.t2]), (self.lola, [self.ctx.t1, self.ctx.t2, self.ctx.t3])):
            for t in topics:
                TopicProgress.objects.create(student=s, topic=t)
        grade_quiz(self.ctx.quiz1, self.guli, FakePost(answers(self.ctx.q1_items, [True, True])), self.now)
        Submission.objects.create(assignment=self.ctx.a1, student=self.guli)
        self.url = reverse("analytics:course_analytics", args=[self.course.slug])

    def started(self, student, days, **kw):
        at = self.now - timedelta(days=days)
        Enrollment.objects.filter(student=student).update(started_at=at, last_activity_at=at, **kw)

    def rows(self):
        return {r["student"].username: r for r in course_stats.student_rows(self.course)}

    def names(self, query=""):
        resp = self.client.get(self.url + query)
        self.assertEqual(resp.status_code, 200)
        return [r["student"].username for r in resp.context["page"]]


class PositionTests(CourseStatsBase):
    def test_who_is_where(self):
        rows = self.rows()
        where = {n: (r["position"]["stage"], r["position"]["step"] and r["position"]["step"]["item"]) for n, r in rows.items()}
        self.assertEqual(where, {"ali": ("start", None), "vali": (f"m-{self.ctx.m1.pk}", self.ctx.t2),
                                 "guli": (f"m-{self.ctx.m2.pk}", self.ctx.t3), "lola": ("done", None)})
        self.assertEqual({n: (r["progress"], r["topics_done"]) for n, r in rows.items()}, {"ali": (0, 0), "vali": (33, 1), "guli": (67, 2), "lola": (100, 3)})

    def test_waiting_for_teacher_is_shown_when_nothing_else_is_left(self):
        TopicProgress.objects.create(student=self.guli, topic=self.ctx.t3)
        Submission.objects.create(assignment=self.ctx.final, student=self.guli)
        position = self.rows()["guli"]["position"]
        self.assertEqual((position["waiting"], position["step"]["item"]), (True, self.ctx.a1))

    def test_pretest_comes_first(self):
        Attempt.objects.filter(student=self.vali).delete()
        self.assertEqual(self.rows()["vali"]["position"]["stage"], "pretest")

    def test_stages_count_everyone_once(self):
        stages = course_stats.stage_counts(self.course, list(self.rows().values()))
        self.assertEqual([(s["name"], s["count"]) for s in stages if s["count"]], [("Boşlamagan", 1), ("M1", 1), ("M2", 1), ("Yakunlagan", 1)])

    def test_query_count_does_not_grow_with_students(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as few:
            course_stats.student_rows(self.course)
        for i in range(5):
            s = mk_user(f"yana{i}")
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
        with CaptureQueriesContext(connection) as many:
            course_stats.student_rows(self.course)
        self.assertEqual(len(few), len(many))


class FilterTests(CourseStatsBase):
    def setUp(self):
        super().setUp()
        self.login(self.teacher)

    def test_filters(self):
        self.assertEqual(self.names(), ["lola", "guli", "vali", "ali"])                       # ko'proq o'qigani birinchi
        for query, expected in (("?jins=female", ["lola", "guli"]), ("?jins=male", ["vali"]), ("?jins=none", ["ali"]), ("?holat=idle", ["vali"]),
                                ("?holat=completed", ["lola"]), (f"?bosqich=m-{self.ctx.m2.pk}", ["guli"]), ("?q=GUL", ["guli"]),
                                ("?jins=female&holat=learning", ["guli"]), ("?q=yoq", []), ("?tartib=name", ["ali", "guli", "lola", "vali"]),
                                ("?jins=zzz&holat=zzz&tartib=zzz&sahifa=zzz", ["lola", "guli", "vali", "ali"])):
            self.assertEqual(self.names(query), expected, query)

    def test_summary_follows_filters_but_stages_ignore_the_chosen_stage(self):
        ctx = self.client.get(self.url + f"?jins=female&bosqich=m-{self.ctx.m2.pk}").context
        self.assertEqual((ctx["total"]["total"], ctx["total"]["female"], ctx["all_students"]), (1, 1, 4))
        self.assertEqual(sum(s["count"] for s in ctx["stages"]), 2)

    def test_csv_has_the_filtered_list(self):
        User.objects.filter(pk=self.guli.pk).update(first_name="=1+1", last_name="")
        resp = self.client.get(reverse("analytics:course_csv", args=[self.course.slug]) + "?jins=female&tartib=name")
        rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
        self.assertEqual([r[0] for r in rows[1:]], ["'=1+1", "Lola Test"])
        self.assertEqual((rows[2][2], rows[2][5:8]), ("Ayol", ["3", "3", "100"]))

    def test_only_the_course_teacher(self):
        for user in (mk_user("begona", "teacher"), self.vali):
            self.login(user)
            for url in (self.url, self.url + "?bolim=osish", reverse("analytics:course_csv", args=[self.course.slug])):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_overview_gender_filter(self):
        rows = self.client.get(reverse("analytics:overview") + "?jins=none").context["rows"]
        self.assertEqual([r["e"].student.username for r in rows], ["ali"])


class GroupTests(CourseStatsBase):
    def setUp(self):
        super().setUp()
        self.helper = mk_user("yordamchi", "teacher")
        self.course.co_teachers.add(self.helper)
        self.group = StudentGroup.objects.create(course=self.course, name="1-guruh")
        self.group.teachers.add(self.helper)
        Enrollment.objects.filter(student__in=[self.guli, self.vali]).update(group=self.group)

    def test_group_filter(self):
        self.login(self.teacher)
        self.assertEqual(self.names(f"?guruh={self.group.pk}"), ["guli", "vali"])
        self.assertEqual(self.names("?guruh=none"), ["lola", "ali"])
        self.assertEqual(self.names("?guruh=xato"), ["lola", "guli", "vali", "ali"])

    def test_divided_groups_limit_the_group_teacher(self):
        self.login(self.helper)
        self.assertEqual(len(self.names()), 4)
        Course.objects.filter(pk=self.course.pk).update(groups_divided=True)
        self.assertEqual(self.names(), ["guli", "vali"])
        self.assertEqual(self.client.get(self.url + "?bolim=qiyin").context["d"]["total"], 2)
        body = self.client.get(reverse("analytics:course_csv", args=[self.course.slug])).content.decode()
        self.assertNotIn("Lola", body)
        stats = lambda s: self.client.get(reverse("analytics:student_stats", args=[self.course.slug, s.pk])).status_code
        self.assertEqual((stats(self.guli), stats(self.lola)), (200, 403))

    def test_removed_student_leaves_the_numbers(self):
        Enrollment.objects.get(student=self.lola).set_access("removed")
        self.login(self.teacher)
        self.assertEqual(self.names(), ["guli", "vali", "ali"])
        funnel = self.client.get(self.url + "?bolim=qiyin").context["d"]["funnel"]
        self.assertEqual([f["done"] for f in funnel], [2, 1, 0])
        self.login(self.lola)
        self.assertEqual(self.client.get(reverse("analytics:overview")).context["courses"], [])


class GrowthTests(CourseStatsBase):
    def test_group_compares_only_students_with_both_results(self):
        # kirish testi hammada A: 50%, B: 50%. Kursdagi testi faqat gulida bor: 100%
        g = course_stats.group_growth(self.course, list(self.rows().values()))
        self.assertEqual((g["students"], g["pre"], g["now"], g["delta"]), (1, 50.0, 100.0, 50.0))
        self.assertEqual({c["name"]: (c["pre"], c["final"], c["students"]) for c in g["comps"]}, {"A": (50.0, 100.0, 1), "B": (50.0, 100.0, 1)})

    def test_unfinished_work_does_not_look_like_a_drop(self):
        for topic in (self.ctx.t1, self.ctx.t2, self.ctx.t3):                                  # uchta mavzu testidan bittasi ishlangan
            quiz, _ = mk_quiz(self.course, None, "topic", topic=topic)
            if topic == self.ctx.t1:
                Attempt.objects.create(quiz=quiz, student=self.vali, score=90, percent=90, passed=True)
        row = self.rows()["vali"]
        self.assertEqual((row["score"], row["growth"]["now"], row["growth"]["delta"]), (30.0, 90.0, 40.0))

    def test_page(self):
        self.login(self.teacher)
        self.assertEqual([r["student"] for r in self.client.get(self.url + "?bolim=osish").context["g"]["rows"]], [self.guli])
        self.assertEqual(self.client.get(self.url + "?bolim=osish&jins=male").context["g"]["students"], 0)
        self.ctx.pre.delete()
        self.assertContains(self.client.get(self.url + "?bolim=osish"), "kiriş testi yöq")


class StudentViewTests(CourseStatsBase):
    def test_everything_in_one_view(self):
        quiz, _ = mk_quiz(self.course, None, "topic", topic=self.ctx.t1)
        Attempt.objects.create(quiz=quiz, student=self.guli, score=80, percent=80, passed=True)
        question = OpenQuestion.objects.create(course=self.course, topic=self.ctx.t1, text="?")
        OpenAnswer.objects.create(question=question, student=self.guli, text="javob")
        s = student_stats(self.guli, self.course)
        first = s["sheet"]["modules"][0]
        self.assertEqual([(w["kind"], w["score"], w["pending"]) for w in first["topics"][0]["works"]], [("quiz", 80.0, False), ("question", None, True)])
        self.assertEqual((first["topics"][0]["score"], s["row"]["score"]), (40.0, 40.0))         # courses/points.py bilan bir xil
        self.assertEqual([(w["kind"], w["score"], w["pending"]) for w in first["works"]], [("quiz", 100.0, False), ("assignment", None, True)])
        self.assertTrue(s["sheet"]["modules"][1]["topics"][0]["current"])
        self.login(self.guli)
        page = self.client.get(reverse("analytics:student_stats_me", args=[self.course.slug]))
        self.assertContains(page, 'id="osish"')
        self.assertNotContains(page, reverse("community:start_chat", args=[self.guli.pk]))
        self.assertContains(page, reverse("courses:learn", args=[self.course.slug]))


class GenderFieldTests(BaseTest):
    def test_registration_with_and_without_gender(self):
        for name, extra, saved in (("a1", {"gender": "female"}, "female"), ("a2", {}, "")):
            self.client.post(reverse("accounts:register"), {"role": "student", "username": name, "first_name": "A", "last_name": "B",
                                                            "email": f"{name}@t.uz", "password1": PW, "password2": PW, **extra})
            self.assertEqual(User.objects.get(username=name).gender, saved)
            self.client.logout()

    def test_profile_and_admin_forms(self):
        s = mk_user("s1")
        self.login(s)
        self.client.post(reverse("accounts:profile"), {"first_name": "A", "last_name": "B", "email": "a@t.uz", "gender": "male"})
        s.refresh_from_db()
        self.assertEqual(s.gender, "male")
        self.login(mk_user("boss", "admin"))
        self.client.post(reverse("accounts:user_edit", args=[s.pk]), {"role": "student", "username": "s1", "first_name": "A", "last_name": "B", "email": "a@t.uz", "gender": ""})
        s.refresh_from_db()
        self.assertEqual(s.gender, "")

    def test_gender_is_not_on_the_public_profile(self):
        s = mk_user("s1", gender="female")
        self.login(mk_user("s2"))
        self.assertNotContains(self.client.get(reverse("accounts:profile_public", args=[s.username])), "Ayol")
