"""Telefon va planshet ko'rinishi: ☰ menyu, kartaga aylanadigan jadvallar va yig'ilgan CSS/JS."""
import re
from pathlib import Path

from django.conf import settings
from django.urls import reverse

from .helpers import BaseTest, mk_user

DIST = Path(settings.BASE_DIR) / "static" / "dist"


class ResponsiveTests(BaseTest):
    def setUp(self):
        self.teacher = mk_user("resp_teacher", "teacher")
        self.client.force_login(self.teacher)

    def test_menu_button_controls_the_menu(self):
        html = self.client.get(reverse("courses:course_list")).content.decode()
        self.assertRegex(html, r'<button data-menu-toggle[^>]*aria-controls="main-menu"[^>]*aria-expanded="false"')
        self.assertIn('id="main-menu"', html)
        self.assertNotIn("data-collapse-toggle", html)   # Flowbite ham ulansa, menyu ikki marta ochilib-yopiladi

    def test_menu_is_always_visible_on_desktop(self):
        html = self.client.get(reverse("courses:course_list")).content.decode()
        self.assertIn('classList.toggle("nav-rows",rows)', html)
        self.assertIn(".nav-rows .main-menu", (DIST / "tailwind.css").read_text(encoding="utf-8"))

    def test_template_comments_do_not_leak_onto_the_page(self):
        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):      # {# #} faqat bir qatorda ishlaydi
            for line in path.read_text(encoding="utf-8").splitlines():
                self.assertEqual(line.count("{#"), line.count("#}"), f"{path.name}: {line[:80]}")

    def test_every_wide_table_stacks_on_phone(self):
        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            for table in re.findall(r"<table class=\"tbl[^>]*>.*?</table>", path.read_text(encoding="utf-8"), re.S):
                head = table.split("</thead>")[0] if "</thead>" in table else ""
                if head.count("<th") - head.count("<thead") >= 5:
                    self.assertIn("tbl-stack", table[:60], path.name)

    def test_built_files_are_up_to_date(self):
        css = (DIST / "tailwind.css").read_text(encoding="utf-8")
        for rule in (".nav-wide", ".menu-open", ".tbl-stack", "(pointer:coarse)"):
            self.assertIn(rule, css.replace("(pointer: coarse)", "(pointer:coarse)"), rule)
        self.assertIn("data-menu-toggle", (DIST / "app.js").read_text(encoding="utf-8"))
        self.assertIn("rte-more", (DIST / "rich-editor.js").read_text(encoding="utf-8"))
