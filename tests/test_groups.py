"""Guruhlar, kursning bir nechta o'qituvchisi, talabani chiqarish va bloklash."""
from django.urls import reverse

from analytics import services as analytics
from assessments.models import OpenAnswer, OpenQuestion, Submission
from assessments.services import grade_submission
from community import chat
from community.models import Notification
from courses.access import can_grade, teachers_of, visible_enrollments
from courses.manage import announce_topic
from courses.models import Course, Enrollment, StudentGroup
from gamification.services import leaderboard

from .helpers import BaseTest, enroll, full_course, mk_assignment, mk_user, pass_pretest


class GroupBase(BaseTest):
    def setUp(self):
        self.main, self.co, self.co2, self.stranger = (mk_user(n, "teacher") for n in ("main", "co", "co2", "stranger"))
        self.admin = mk_user("boss", "admin")
        self.s1, self.s2, self.s3 = (mk_user(n) for n in ("s1", "s2", "s3"))
        self.ctx = full_course(self.main)
        self.course, self.topic = self.ctx.course, self.ctx.t1
        for s in (self.s1, self.s2, self.s3):
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
        self.course.co_teachers.set([self.co, self.co2])
        self.g1, self.g2 = (StudentGroup.objects.create(course=self.course, name=n) for n in ("A", "B"))
        self.g1.teachers.set([self.co])
        self.g2.teachers.set([self.co2])
        self.course.enrollments.filter(student=self.s1).update(group=self.g1)
        self.course.enrollments.filter(student=self.s2).update(group=self.g2)
        self.question = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="Savol?", max_score=10, pass_score=6)
        self.assignment = mk_assignment(self.course, kind="topic", topic=self.topic)

    def divide(self):
        self.course.groups_divided = True
        self.course.save()

    def url(self, name, *args):
        return reverse(f"courses:{name}", args=[self.course.slug, *args])

    def seen(self, user):
        return set(visible_enrollments(user).values_list("student__username", flat=True))

    def close(self, student, kind="removed", by=None, **data):
        self.login(by or self.main)
        return self.client.post(self.url("students_close"), {"talaba": student.pk, "tur": kind, "sabab": "Darsga kelmadi", "tasdiq": "1", **data})

    def row(self, student):
        return Enrollment.objects.get(course=self.course, student=student)


class VisibilityTests(GroupBase):
    def test_everyone_works_with_everyone_until_divided(self):
        for user in (self.main, self.co, self.co2, self.admin):
            self.assertEqual(self.seen(user), {"s1", "s2", "s3"})
        self.assertEqual(self.seen(self.stranger), set())
        self.assertEqual(self.seen(self.s1), set())
        self.assertEqual(teachers_of(self.course, self.s1), [self.main, self.co, self.co2])

    def test_divided(self):
        self.divide()
        self.assertEqual(self.seen(self.co), {"s1"})
        self.assertEqual(self.seen(self.co2), {"s2"})
        for user in (self.main, self.admin):
            self.assertEqual(self.seen(user), {"s1", "s2", "s3"})
        self.assertEqual(teachers_of(self.course, self.s1), [self.co])
        self.assertEqual(teachers_of(self.course, self.s3), [self.main])               # guruhsiz talaba egasiz qolmaydi
        self.assertTrue(can_grade(self.co, self.course, self.s1))
        self.assertFalse(can_grade(self.co, self.course, self.s2))

    def test_inactive_group_teacher_falls_back_to_main(self):
        self.divide()
        self.co.is_active = False
        self.co.save()
        self.assertEqual(teachers_of(self.course, self.s1), [self.main])
        self.assertEqual(chat.responders(self.course, self.s1), [self.main])
        self.assertIn(chat.course_room(self.course, self.s1), chat.answered_rooms(self.main))

    def test_former_teacher_leaves_groups(self):
        self.divide()
        self.course.co_teachers.remove(self.co)
        self.course.save()
        self.assertFalse(self.g1.teachers.exists())
        self.assertEqual(self.seen(self.co), set())
        self.assertFalse(self.course.can_manage(self.co))

    def test_list_and_single_rules_agree(self):
        """managed_by va can_manage, answered_rooms va can_access_room bir xil natija berishi shart."""
        rooms = [chat.course_room(self.course, s) for s in (self.s1, self.s2, self.s3)] + [chat.item_room("question", self.question, self.s1)]
        def check():
            for user in (self.main, self.co, self.co2, self.stranger):
                self.assertEqual(self.course in Course.objects.managed_by(user), self.course.can_manage(user))
                listed = set(chat.answered_rooms(user))
                for room in rooms:
                    self.assertEqual(room in listed, chat.can_access_room(user, room), (user.username, room.student.username))
                    self.assertEqual(chat.can_message(user, room.student), room.student.pk in chat.answered_enrollments(user).values_list("student", flat=True))
        check()
        self.divide()
        check()
        self.course.chat_responders.set([self.stranger])
        check()
        self.assertEqual(chat.responders(self.course, self.s1), [self.co])
        self.assertEqual(chat.responders(self.course, self.s3), [self.stranger])


class DividedPagesTests(GroupBase):
    def setUp(self):
        super().setUp()
        self.divide()
        self.subs = {}
        for s in (self.s1, self.s2):
            chat.send_message(chat.item_room("assignment", self.assignment, s), s, "print(1)", is_code=True)
            chat.send_message(chat.item_room("question", self.question, s), s, "Javobim")
            self.subs[s] = Submission.objects.get(student=s)

    def test_only_own_teacher_is_notified(self):
        for user, n in ((self.co, 1), (self.co2, 1), (self.main, 0)):
            self.assertEqual(Notification.objects.filter(user=user, url__startswith="/topshir").count()
                             + Notification.objects.filter(user=user, text__contains="topşiriğini yubordi").count() >= 1, bool(n))

    def test_other_groups_work_is_closed(self):
        answer = OpenAnswer.objects.get(student=self.s2)
        closed = [self.subs[self.s2].get_absolute_url(), reverse("assessments:submission_grade", args=[self.subs[self.s2].pk]),
                  reverse("courses:task_review", args=["assignment", self.assignment.pk, self.s2.pk]),
                  reverse("analytics:student_stats", args=[self.course.slug, self.s2.pk]),
                  reverse("analytics:growth_student", args=[self.course.slug, self.s2.pk]),
                  self.ctx.pre.attempts.get(student=self.s2).get_absolute_url(),
                  reverse("community:chat_room", args=[chat.item_room("question", self.question, self.s2).pk])]
        self.login(self.co)
        for url in closed:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse("assessments:open_answer_grade", args=[answer.pk]), {"score": 5}).status_code, 403)
        self.login(self.co2)
        for url in closed:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_lists_hold_only_own_students(self):
        self.login(self.co)
        pages = [self.topic.get_absolute_url(), self.assignment.get_absolute_url(), reverse("home"), reverse("courses:my_students"),
                 reverse("assessments:open_question_answers", args=[self.question.pk]), self.url("students"), reverse("analytics:overview"),
                 reverse("community:inbox"), self.course.get_absolute_url()]
        for url in pages:
            html = self.client.get(url).content.decode()
            self.assertNotIn("S2 Test", html, url)
        self.assertContains(self.client.get(reverse("assessments:desk_course", args=[self.course.slug]) + f"?b=mavzu-{self.topic.pk}"), "S1 Test")
        self.assertEqual(len(analytics.overview(self.co)["rows"]), 1)
        self.assertEqual(len(analytics.overview(self.main)["rows"]), 3)


class GroupPageTests(GroupBase):
    def test_only_owner_changes_groups(self):
        for user, code in ((self.main, 200), (self.admin, 200), (self.co, 403), (self.stranger, 403)):
            self.login(user)
            self.assertEqual(self.client.get(self.url("groups")).status_code, code)
        self.login(self.co)
        for name, args in (("teachers_save", ()), ("group_create", ()), ("group_save", (self.g1.pk,)), ("group_delete", (self.g1.pk,)), ("students_group", ())):
            self.assertEqual(self.client.post(self.url(name, *args), {"nomi": "X"}).status_code, 403, name)
        self.assertEqual(self.client.get(self.url("course_delete")).status_code, 403)
        self.assertEqual(self.client.get(self.url("course_edit")).status_code, 200)
        self.assertNotContains(self.client.get(self.url("structure")), self.url("course_delete"))

    def test_teachers_and_division_are_saved(self):
        self.login(self.main)
        self.client.post(self.url("teachers_save"), {"oqituvchi": [self.co.pk, self.stranger.pk, self.main.pk, self.s1.pk], "bolingan": "1"})
        self.course.refresh_from_db()
        self.assertTrue(self.course.groups_divided)
        self.assertEqual(set(self.course.co_teachers.all()), {self.co, self.stranger})     # talaba o'qituvchi bo'lib qolmaydi
        self.assertFalse(self.g2.teachers.exists())
        self.assertEqual(Notification.objects.filter(user=self.stranger).count(), 1)
        self.assertEqual(Notification.objects.filter(user=self.co).count(), 0)
        self.assertEqual(self.client.get(self.url("groups")).context["left"], 2)           # s2 (o'qituvchisi ketgan) va s3

    def test_group_create_rename_delete(self):
        self.login(self.main)
        self.client.post(self.url("group_create"), {"nomi": "  Yangi   guruh "})
        self.client.post(self.url("group_create"), {"nomi": "yangi guruh"})
        self.assertEqual(self.course.groups.filter(name__icontains="guruh").count(), 1)
        self.client.post(self.url("group_save", self.g1.pk), {"nomi": "A1", "oqituvchi": [self.co2.pk, self.stranger.pk]})
        self.g1.refresh_from_db()
        self.assertEqual((self.g1.name, list(self.g1.teachers.all())), ("A1", [self.co2]))
        self.client.post(self.url("group_delete", self.g1.pk))
        self.assertIsNone(self.row(self.s1).group)

    def test_move_students(self):
        other = StudentGroup.objects.create(course=full_course(self.main, slug="boshqa").course, name="Begona")
        self.login(self.main)
        self.client.post(self.url("students_group"), {"talaba": [self.s1.pk, self.s3.pk], "guruh": self.g2.pk})
        self.assertEqual(self.g2.enrollments.count(), 3)
        self.client.post(self.url("students_group"), {"talaba": [self.s1.pk], "guruh": "0"})
        self.assertIsNone(self.row(self.s1).group)
        self.assertEqual(self.client.post(self.url("students_group"), {"talaba": [self.s1.pk], "guruh": other.pk}).status_code, 404)

    def test_filters(self):
        self.login(self.main)
        for query, names in (("", 3), (f"?guruh={self.g1.pk}", 1), ("?guruh=0", 1), ("?q=s2+test", 1), ("?holat=yopiq", 0), ("?guruh=x", 3)):
            self.assertEqual(len(self.client.get(self.url("students") + query).context["rows"]), names, query)

    def test_copy_keeps_teachers_not_groups(self):
        self.divide()
        self.login(self.main)
        self.client.post(self.url("course_duplicate"))
        copy = Course.objects.exclude(pk=self.course.pk).get()
        self.assertEqual((copy.co_teachers.count(), copy.groups_divided, copy.groups.count()), (2, False, 0))


class CloseTests(GroupBase):
    def test_reason_is_required(self):
        self.assertEqual(self.close(self.s1, sabab="  ").status_code, 400)
        self.assertEqual(self.close(self.s1, sabab="x" * 501).status_code, 400)
        self.assertTrue(self.row(self.s1).is_open)

    def test_opening_the_page_changes_nothing(self):
        self.login(self.main)
        self.assertContains(self.client.get(self.url("students_close") + f"?talaba={self.s1.pk}"), "S1 Test")
        self.client.post(self.url("students_close"), {"talaba": [self.s1.pk, self.s2.pk]})
        self.assertEqual(self.course.enrollments.current().count(), 3)

    def test_removed_student_loses_access_and_can_return(self):
        room = chat.course_room(self.course, self.s1)
        chat.send_message(room, self.main, "Salom")
        self.close(self.s1)
        row = self.row(self.s1)
        self.assertEqual((row.access, row.access_reason, row.access_by), ("removed", "Darsga kelmadi", self.main))
        self.assertTrue(Notification.objects.filter(user=self.s1, text__contains="Darsga kelmadi").exists())
        self.login(self.s1)
        page = self.client.get(self.course.get_absolute_url())
        self.assertContains(page, "Darsga kelmadi")
        self.assertRedirects(self.client.get(self.topic.get_absolute_url()), self.course.get_absolute_url())
        self.assertRedirects(self.client.get(reverse("assessments:quiz_take", args=[self.ctx.quiz1.pk])), self.course.get_absolute_url())
        for url in (reverse("community:chat_room", args=[room.pk]), reverse("courses:task_chat", args=["question", self.question.pk]),
                    reverse("analytics:student_stats_me", args=[self.course.slug]), reverse("analytics:growth", args=[self.course.slug]),
                    reverse("gamification:leaderboard", args=[self.course.slug])):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.get(reverse("community:course_chat", args=[self.course.slug])).status_code, 404)
        self.assertEqual(chat.unread_count(self.s1), 0)
        self.assertFalse(chat.can_message(self.s1, self.main))
        self.client.post(reverse("courses:enroll", args=[self.course.slug]))
        self.assertTrue(self.row(self.s1).is_open)
        self.assertTrue(self.ctx.pre.attempts.filter(student=self.s1).exists())
        self.assertEqual(self.row(self.s1).group, self.g1)

    def test_blocked_student_cannot_enroll_until_restored(self):
        self.close(self.s1, "blocked")
        self.login(self.s1)
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), reverse("courses:enroll", args=[self.course.slug]))
        self.client.post(reverse("courses:enroll", args=[self.course.slug]))
        self.assertEqual(self.row(self.s1).access, "blocked")
        self.login(self.main)
        self.client.post(self.url("students_restore"), {"bitta": self.s1.pk})
        self.assertTrue(self.row(self.s1).is_open)
        self.login(self.s1)
        self.assertEqual(self.client.get(self.topic.get_absolute_url()).status_code, 200)

    def test_closed_students_leave_the_lists(self):
        self.close(self.s1)
        self.assertEqual(self.seen(self.main), {"s2", "s3"})
        self.assertEqual({r["student"].username for r in leaderboard(self.course)}, {"s2", "s3"})
        announce_topic(self.topic)
        self.assertFalse(Notification.objects.filter(user=self.s1, text__contains="Yangi dars").exists())
        self.assertTrue(can_grade(self.main, self.course, self.s1))                    # ishi o'qituvchiga ochiq qoladi

    def test_who_can_close(self):
        self.divide()
        self.assertEqual(self.close(self.s1, by=self.stranger).status_code, 403)
        self.assertEqual(self.close(self.s1, by=self.s2).status_code, 403)
        self.close(self.s1, by=self.co2)                                              # begona guruh
        self.assertTrue(self.row(self.s1).is_open)
        self.login(self.co2)
        self.assertEqual(self.client.post(self.url("students_restore"), {"bitta": self.s1.pk}).status_code, 404)
        self.close(self.s1, by=self.co)
        self.assertFalse(self.row(self.s1).is_open)

    def test_grade_while_removed_finishes_after_return(self):
        self.course.modules.all().delete()
        final = self.ctx.final
        sub = Submission.objects.create(assignment=final, student=self.s1, method="zip")
        self.close(self.s1)
        grade_submission(sub, self.main, [(c, c.max_score, "") for c in final.criteria.all()], "")
        self.assertEqual(self.row(self.s1).status, "active")
        self.client.post(self.url("students_restore"), {"bitta": self.s1.pk})
        self.assertEqual(self.row(self.s1).status, "completed")
