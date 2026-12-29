"""Static fayl manzili mazmunga bog'liq: yangilanishdan keyin brauzerda eski CSS/JS qolmaydi."""
import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.test import RequestFactory, override_settings
from django.urls import reverse
from whitenoise.middleware import WhiteNoiseMiddleware

from .helpers import BaseTest, mk_user


class StaticVersionTests(BaseTest):
    def temp_static(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(finders.get_finder.cache_clear)
        finders.get_finder.cache_clear()
        return Path(folder.name)

    def test_url_changes_only_with_content(self):
        source, root = self.temp_static(), self.temp_static()
        with override_settings(STATICFILES_DIRS=[source], STATIC_ROOT=root):
            css = source / "a.css"
            css.write_text("a{}")
            first = static("a.css")
            self.assertRegex(first, r"^/static/a\.css\?v=[0-9a-f]{12}$")
            self.assertEqual(static("a.css"), first)
            css.write_text("a{color:red}")
            second = static("a.css")
            self.assertNotEqual(second, first)
            (root / "a.css").write_text("a{}")      # nginx beradigan eski nusxa
            stale = static("a.css")
            (root / "a.css").write_text("a{color:red}")
            self.assertNotEqual(static("a.css"), stale)

    def test_missing_file_and_folder_do_not_break_the_page(self):
        self.assertEqual(static("yoq/fayl.css"), "/static/yoq/fayl.css")
        self.assertEqual(static("dist/"), "/static/dist/")

    def test_site_and_admin_pages_use_versions(self):
        self.client.force_login(mk_user("static_admin", "admin", is_staff=True, is_superuser=True))
        for url in (reverse("courses:course_list"), reverse("admin:index"), reverse("admin:courses_course_add")):
            html = self.client.get(url).content.decode()
            links = re.findall(r'(?:href|src)="(/static/[^"]+\.(?:css|js)[^"]*)"', html)
            self.assertTrue(links, url)
            self.assertEqual([x for x in links if "?v=" not in x], [], url)

    def test_whitenoise_prefers_project_file_over_old_collected_copy(self):
        root = self.temp_static()
        (root / "dist").mkdir()
        (root / "dist" / "tailwind.css").write_text("/* eski */")
        with override_settings(STATIC_ROOT=root, DEBUG=False):
            r = WhiteNoiseMiddleware(lambda request: None)(RequestFactory().get(static("dist/tailwind.css")))
            body = b"".join(r.streaming_content)
        self.assertEqual(body, (Path(settings.BASE_DIR) / "static/dist/tailwind.css").read_bytes())
