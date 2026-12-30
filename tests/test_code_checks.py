"""Kod topshiriqlarini avtomatik baholash: navbat, ball, o'qituvchi bahosi, ruxsatlar va ajratilgan muhit."""
import io
import os
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock, skipUnless

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings
from assessments import autocheck, sandbox, trials
from assessments.models import CodeCheck, CodeRun, CodeRunner, CodeTest, CodeTrial, Submission
from courses.duplicate import duplicate_course

from .helpers import BaseTest, enroll, full_course, mk_assignment, mk_user, send_answer, zip_upload

CODE = "print(int(input()) * 2)"


class FakeProgram:
    """Haqiqiy muhit o'rniga: kiritilgan sonni ikkiga ko'paytiradi."""

    calls, broken, answer, crash = 0, None, None, False

    def __init__(self, language, files, entry):
        self.files = files

    def __enter__(self):
        if FakeProgram.crash:
            raise sandbox.SandboxError("buzildi")
        return self

    def __exit__(self, *exc):
        pass

    def build(self):
        return FakeProgram.broken

    def run(self, stdin="", extra="", seconds=2):
        FakeProgram.calls += 1
        return FakeProgram.answer or sandbox.Result("ok", f"{int(stdin) * 2}  \n\n")


class CodeBase(BaseTest):
    def setUp(self):
        self.teacher, self.student = mk_user("teacher", "teacher"), mk_user("s1")
        self.ctx = full_course(self.teacher)
        enroll(self.ctx.course, self.student)
        self.a = mk_assignment(self.ctx.course, self.ctx.m1)
        self.check = CodeCheck.objects.create(assignment=self.a)
        for stdin, expected, weight, is_open in (("2", "4", 1, True), ("5", "10", 1, False), ("7", "maxfiy-javob", 2, False)):
            CodeTest.objects.create(check_config=self.check, stdin=stdin, expected=expected, weight=weight, is_open=is_open)
        FakeProgram.calls, FakeProgram.broken, FakeProgram.answer, FakeProgram.crash = 0, None, None, False
        patcher = mock.patch.object(sandbox, "Program", FakeProgram)
        patcher.start()
        self.addCleanup(patcher.stop)

    def submit(self, files=None, assignment=None):
        from assessments.services import process_submission

        sub = Submission.objects.create(assignment=assignment or self.a, student=self.student, zip_file=zip_upload(files or {"main.py": CODE}))
        process_submission(sub)
        return sub

    def work(self):
        """Navbatni kutish vaqtisiz bo'shatadi."""
        CodeRun.objects.filter(status="queued").update(queued_at=timezone.now() - autocheck.DELAY)
        while run := autocheck.claim():
            autocheck.process(run)

    def url(self, name, obj):
        return reverse(f"assessments:{name}", args=[obj.pk])


class GradingTests(CodeBase):
    def test_grade_from_weights(self):
        sub = self.submit()
        self.work()
        sub.refresh_from_db()
        self.assertEqual((sub.status, sub.total_score, sub.passed, sub.graded_by), ("graded", 50, False, None))
        self.assertEqual(sum(s.score for s in sub.scores.all()), 50)
        self.assertTrue(self.student.notifications.filter(url=sub.get_absolute_url()).exists())

    def test_waits_for_more_files(self):
        self.submit()
        self.assertIsNone(autocheck.claim())

    def test_claimed_once(self):
        sub = self.submit()
        autocheck.enqueue(sub, now=True)
        self.assertIsNotNone(autocheck.claim())
        self.assertIsNone(autocheck.claim())

    def test_new_file_during_run_discards_old_result(self):
        sub = self.submit()
        autocheck.enqueue(sub, now=True)
        run = autocheck.claim()
        autocheck.enqueue(sub)
        autocheck.process(run)
        sub.refresh_from_db()
        self.assertEqual((sub.status, sub.code_run.status), ("submitted", "queued"))

    def test_teacher_grade_is_never_replaced(self):
        sub = self.submit()
        self.login(self.teacher)
        scores = {f"s_{c.pk}": c.max_score for c in self.a.criteria.all()}
        self.client.post(self.url("submission_grade", sub), scores)
        self.work()
        sub.refresh_from_db()
        self.assertEqual((sub.total_score, sub.graded_by), (100, self.teacher))
        self.assertEqual(sub.code_run.percent, 50)

    def test_teacher_changes_automatic_grade(self):
        sub = self.submit()
        self.work()
        self.login(self.teacher)
        self.client.post(self.url("submission_grade", sub), {f"s_{c.pk}": c.max_score for c in self.a.criteria.all()})
        self.client.post(self.url("code_check_again", sub))
        self.work()
        sub.refresh_from_db()
        self.assertEqual((sub.total_score, sub.graded_by), (100, self.teacher))

    def test_suggestion_mode(self):
        CodeCheck.objects.update(auto_publish=False)
        sub = self.submit()
        self.work()
        sub.refresh_from_db()
        self.assertEqual(sub.status, "submitted")
        self.login(self.teacher)
        self.assertContains(self.client.get(sub.get_absolute_url()), self.url("code_grade_accept", sub))
        form = self.client.get(self.url("submission_grade", sub)).context["form"]
        self.assertEqual(sum(f.initial for n, f in form.fields.items() if n.startswith("s_")), 50)
        self.client.post(self.url("code_grade_accept", sub), {"score": "90"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "submitted")
        self.client.post(self.url("code_grade_accept", sub), {"score": "50"})
        sub.refresh_from_db()
        self.assertEqual((sub.total_score, sub.graded_by), (50, self.teacher))

    def test_build_error_is_zero(self):
        FakeProgram.broken = sandbox.Result("error", err="main.cpp:1: xato")
        sub = self.submit()
        self.work()
        sub.refresh_from_db()
        self.assertEqual((sub.total_score, sub.passed), (0, False))
        self.login(self.student)
        self.assertContains(self.client.get(sub.get_absolute_url()), "main.cpp:1: xato")

    def test_unknown_main_file_goes_to_teacher(self):
        sub = self.submit({"a.py": "x", "b.py": "y"})
        self.work()
        sub.refresh_from_db()
        self.assertEqual((sub.status, sub.code_run.status, sub.code_run.note), ("submitted", "failed", "entry"))

    def test_broken_sandbox_never_grades(self):
        FakeProgram.crash = True
        sub = self.submit()
        for _ in range(autocheck.MAX_TRIES):
            CodeRun.objects.update(queued_at=timezone.now() - autocheck.DELAY)
            run = autocheck.claim()
            with self.assertRaises(sandbox.SandboxError):
                autocheck.process(run)
            autocheck.give_up(run)
        sub.refresh_from_db()
        self.assertEqual((sub.status, sub.code_run.status, sub.code_run.note), ("submitted", "failed", "sandbox"))

    def test_endless_loop_stops_early(self):
        for _ in range(5):
            CodeTest.objects.create(check_config=self.check, stdin="1", expected="2")
        FakeProgram.answer = sandbox.Result("timeout")
        sub = self.submit()
        self.work()
        self.assertEqual(FakeProgram.calls, autocheck.MAX_TIMEOUTS)
        self.assertEqual(CodeRun.objects.get(submission=sub).results[-1]["status"], "skipped")

    def test_no_check_no_queue(self):
        self.submit(assignment=self.ctx.a1)
        self.assertFalse(CodeRun.objects.exists())

    def test_code_written_in_answer(self):
        topic_task = mk_assignment(self.ctx.course, None, "topic", topic=self.ctx.t1)
        check = CodeCheck.objects.create(assignment=topic_task)
        CodeTest.objects.create(check_config=check, stdin="3", expected="6")
        self.ctx.course.progressive = False
        self.ctx.course.save()
        from tests.helpers import pass_pretest

        pass_pretest(self.ctx, self.student)
        send_answer(topic_task, self.student, CODE, code=True)
        sub = topic_task.submissions.get()
        self.assertEqual(autocheck.prepare("python", sub), ({"main.py": CODE}, "main.py"))
        self.work()
        sub.refresh_from_db()
        self.assertEqual((sub.total_score, sub.passed), (100, True))


class EntryTests(SimpleTestCase):
    def test_find_entry(self):
        for lang, files, expected in (
            ("python", {"app/x.py": "", "app/main.py": "", "app/z/main.py": ""}, "app/main.py"),
            ("python", {"ish.py": "", "README.md": ""}, "ish.py"),
            ("python", {"a.py": "", "b.py": ""}, None),
            ("cpp", {"a.cpp": "int f(){}", "b.cpp": "int main() {}"}, "b.cpp"),
            ("java", {"p/A.java": "class A{}", "p/B.java": "public static void main(String[] a)"}, "p/B.java"),
        ):
            self.assertEqual(autocheck.find_entry(lang, list(files.items())), expected)

    def test_normalize(self):
        self.assertEqual(autocheck.normalize("a  \r\nb\n\n"), autocheck.normalize("a\nb"))
        self.assertNotEqual(autocheck.normalize("a b"), autocheck.normalize("a  b"))


class PageTests(CodeBase):
    def form(self, *tests, **extra):
        data = {"enabled": "on", "language": "python", "time_limit": 2, "auto_publish": "on", "tests-TOTAL_FORMS": len(tests), "tests-INITIAL_FORMS": 0}
        for i, row in enumerate(tests):
            data |= {f"tests-{i}-{k}": v for k, v in row.items()}
        return data | extra

    def test_create_config(self):
        self.login(self.teacher)
        url = self.url("code_check_edit", self.ctx.a1)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, self.form({}, {"stdin": " 1\r\n2\r\n", "expected": "3", "weight": 1}))        # birinchi qator sahifada olib tashlangan
        test = self.ctx.a1.code_check.tests.get()
        self.assertEqual((test.stdin, test.expected, test.is_open), (" 1\n2\n", "3", False))

    def test_bad_config(self):
        self.login(self.teacher)
        url = self.url("code_check_edit", self.ctx.a1)
        for data in (self.form(), self.form({"stdin": "1", "weight": 1}), self.form({"code": "f()", "expected": "3", "weight": 1}, language="cpp")):
            self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertFalse(CodeCheck.objects.filter(assignment=self.ctx.a1).exists())

    def test_hidden_tests_stay_hidden(self):
        FakeProgram.answer = sandbox.Result("error", "talaba-chiqishi", "yopiq-xato")
        CodeTest.objects.filter(is_open=True).delete()
        sub = self.submit()
        self.work()
        self.login(self.student)
        page = self.client.get(sub.get_absolute_url())
        for secret in ("maxfiy-javob", "yopiq-xato", "talaba-chiqishi"):
            self.assertNotContains(page, secret)
        self.login(self.teacher)
        self.assertContains(self.client.get(sub.get_absolute_url()), "maxfiy-javob")

    def test_only_course_teacher(self):
        sub = self.submit()
        for user in (self.student, mk_user("other", "teacher")):
            self.login(user)
            self.assertNotEqual(self.client.get(self.url("code_check_edit", self.a)).status_code, 200)
            for name, obj in (("code_check_all", self.a), ("code_check_again", sub), ("code_grade_accept", sub)):
                self.assertIn(self.client.post(self.url(name, obj)).status_code, (302, 403))
        sub.refresh_from_db()
        self.assertEqual(sub.status, "submitted")

    def test_check_all_skips_teacher_grades(self):
        self.submit()
        self.work()
        self.assertEqual(autocheck.enqueue_all(self.a.submissions), 1)
        Submission.objects.update(status="graded", graded_by=self.teacher)
        self.assertEqual(autocheck.enqueue_all(self.a.submissions), 0)

    def test_runner_state(self):
        self.assertEqual(autocheck.runner_state("python"), "off")
        runner = CodeRunner.objects.create(seen_at=timezone.now(), languages=["python"])
        self.assertEqual((autocheck.runner_state("python"), autocheck.runner_state("java")), ("ok", "language"))
        runner.seen_at -= timedelta(minutes=5)
        runner.save()
        self.assertEqual(autocheck.runner_state("python"), "off")

    def test_duplicate_course(self):
        copy = duplicate_course(self.ctx.course, "nusxa")
        self.assertEqual(CodeTest.objects.filter(check_config__assignment__course=copy).count(), 3)


class GuardTests(SimpleTestCase):
    def test_worker_refuses_without_protection(self):
        with mock.patch.object(sandbox, "self_check", side_effect=sandbox.SandboxError("yo'q")), self.assertRaises(CommandError):
            call_command("run_code_checks", "--check")

    def test_memory_guard(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "a/b").mkdir(parents=True)
        listing = root / "cgroup"
        listing.write_text("0::/a/b\n")
        limit = lambda: sandbox._cgroup_limit("memory", "memory.max", "memory.limit_in_bytes", root, listing)     # noqa: E731
        self.assertIsNone(limit())
        (root / "a/b/memory.max").write_text("max\n")
        (root / "a/memory.max").write_text("1000\n")
        self.assertEqual(limit(), 1000)
        with mock.patch.object(sandbox, "_cgroup_limit", return_value=None), self.assertRaises(sandbox.SandboxError):
            sandbox.memory_guard()


def _sandbox_works():
    try:
        with sandbox.Program("python", {"main.py": "print(1)"}, "main.py") as p:
            return p.run().out == "1\n"
    except (sandbox.SandboxError, OSError):
        return False


@skipUnless(_sandbox_works(), "bubblewrap yo'q yoki bu muhitda ishlamaydi")
class SandboxTests(SimpleTestCase):
    def go(self, code, language="python", name="main.py", **kw):
        with sandbox.Program(language, {name: code}, name) as program:
            return program.build() or program.run(**kw)

    def test_input_output_and_extra_code(self):
        self.assertEqual(self.go("def f(x): return x + 1\nprint(input())", stdin="ş\n", extra="print(f(1))").out, "ş\n2\n")

    def test_limits(self):
        self.assertEqual(self.go("while True: pass", seconds=1).status, "timeout")
        self.assertEqual(self.go("import time; time.sleep(30)", seconds=1).status, "timeout")
        self.assertEqual(self.go("while True: print('x' * 9999)").status, "output")
        self.assertEqual(self.go("x = bytearray(1024 ** 3)").status, "error")

    def test_isolation(self):
        with mock.patch.object(os, "geteuid", return_value=1000):       # testlar root bilan ishlasa ham himoyaning o'zi sinaladi
            sandbox.self_check([Path(__file__), Path(__file__).parent])

    def test_escaping_paths_are_dropped(self):
        with sandbox.Program("python", {"main.py": "print(1)", "../x.py": "", "/y.py": "", "a//b.py": ""}, "main.py") as program:
            self.assertEqual(list(program.files), ["main.py"])

    def test_compiled_language(self):
        if "cpp" not in sandbox.available_languages():
            self.skipTest("g++ yo'q")
        code = "#include <iostream>\nint main(){int a;std::cin>>a;std::cout<<a*a;}"
        self.assertEqual(self.go(code, "cpp", "main.cpp", stdin="4").out, "16")
        self.assertEqual(self.go("int main({", "cpp", "main.cpp").status, "error")


class TrialTests(CodeBase):
    """«Sinab ko'rish»: ochiq misollarda, bahosiz."""

    def setUp(self):
        super().setUp()
        from tests.helpers import pass_pretest

        PlatformSettings.get()
        PlatformSettings.objects.update(progressive_learning=False)
        pass_pretest(self.ctx, self.student)
        self.runner = CodeRunner.objects.create(seen_at=timezone.now(), languages=["python"])
        self.task = mk_assignment(self.ctx.course, None, "topic", topic=self.ctx.t1)
        check = CodeCheck.objects.create(assignment=self.task)
        CodeTest.objects.create(check_config=check, stdin="3", expected="6", is_open=True)
        CodeTest.objects.create(check_config=check, stdin="4", expected="yopiq-javob")
        self.login(self.student)
        self.html = f"<pre><code>{CODE}</code></pre>"

    def attempt(self, assignment=None, **data):
        return self.client.post(self.url("code_try", assignment or self.task), data)

    def run_all(self):
        while trial := trials.claim():
            trials.process(trial)

    def test_only_open_examples_and_no_grade(self):
        self.assertContains(self.client.get(self.ctx.t1.get_absolute_url()), "data-code-try")
        self.assertContains(self.attempt(text=self.html), "data-try-waiting")
        self.assertEqual(CodeTrial.objects.get().files, {"main.py": CODE})
        self.run_all()
        page = self.client.get(self.url("code_try", self.task))
        self.assertContains(page, "1/1")
        self.assertNotContains(page, "yopiq-javob")
        self.assertNotContains(page, "data-try-waiting")
        self.assertEqual((FakeProgram.calls, CodeTrial.objects.get().files), (1, {}))
        self.assertFalse(Submission.objects.exists() or CodeRun.objects.exists())

    def test_one_at_a_time_then_replaced(self):
        self.attempt(text=self.html)
        self.assertEqual(self.attempt(text=self.html).status_code, 400)
        self.run_all()
        self.assertEqual(self.attempt(text=self.html).status_code, 200)
        self.assertEqual(CodeTrial.objects.count(), 1)

    def test_dead_runner(self):
        self.attempt(text=self.html)
        CodeTrial.objects.update(queued_at=timezone.now() - trials.WAIT - timedelta(seconds=1))
        self.assertContains(self.client.get(self.url("code_try", self.task)), "Hozir sinab bölmadi")
        self.assertIsNone(trials.claim())
        CodeRunner.objects.update(seen_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(self.attempt(text=self.html).status_code, 400)
        self.assertNotContains(self.client.get(self.ctx.t1.get_absolute_url()), "data-code-try")

    def test_sandbox_failure(self):
        FakeProgram.crash = True
        self.attempt(text=self.html)
        trial = trials.claim()
        with self.assertRaises(sandbox.SandboxError):
            trials.process(trial)
        trials.give_up(trial)
        self.assertContains(self.client.get(self.url("code_try", self.task)), "Hozir sinab bölmadi")

    def test_nothing_to_run(self):
        self.assertEqual(self.attempt(text="<p>faqat matn</p>").status_code, 400)
        self.assertEqual(self.attempt(text="").status_code, 400)
        self.assertFalse(CodeTrial.objects.exists())

    def test_files_and_kept_files(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.attempt(text="", files=[SimpleUploadedFile("main.py", b"a\x00b"), SimpleUploadedFile("yordam.py", b"c")])
        self.assertEqual(CodeTrial.objects.get().files, {"main.py": "ab", "yordam.py": "c"})
        CodeTrial.objects.all().delete()
        send_answer(self.task, self.student, "izoh", files=[SimpleUploadedFile("main.py", b"eski")])
        self.attempt(text="<p>izoh</p>")
        self.assertEqual(CodeTrial.objects.get().files, {"main.py": "eski"})

    def test_module_assignment_zip(self):
        self.assertContains(self.client.get(self.a.get_absolute_url()), "data-code-try")
        self.assertEqual(self.attempt(self.a, method="zip", zip_file=zip_upload({"main.py": CODE})).status_code, 200)
        self.run_all()
        self.assertContains(self.client.get(self.url("code_try", self.a)), "1/1")
        self.assertFalse(Submission.objects.exists())

    def test_github(self):
        from tests.helpers import make_zip

        with mock.patch("assessments.code_views.fetch_snapshot", return_value=(make_zip({"r-HEAD/main.py": CODE}), "")):
            self.attempt(self.a, method="github", github_url="https://github.com/a/r")
        self.assertEqual(CodeTrial.objects.get().files, {"main.py": CODE})

    def test_access(self):
        self.login(mk_user("begona"))
        self.assertEqual(self.attempt(text=self.html).status_code, 400)
        self.login(self.teacher)
        self.assertNotEqual(self.attempt(text=self.html).status_code, 200)
        self.assertFalse(CodeTrial.objects.exists())

    def test_worker_runs_both_queues(self):
        self.attempt(text=self.html)
        sub = self.submit()
        autocheck.enqueue(sub, now=True)
        with mock.patch.object(sandbox, "self_check"), mock.patch.object(sandbox, "memory_guard"), \
                mock.patch.object(sandbox, "available_languages", return_value=["python"]), mock.patch("signal.signal"), mock.patch("os.umask"), \
                mock.patch("assessments.management.commands.run_code_checks.close_old_connections"):
            call_command("run_code_checks", "--once", stdout=io.StringIO())
        sub.refresh_from_db()
        self.assertEqual((CodeTrial.objects.get().status, sub.status), ("done", "graded"))
