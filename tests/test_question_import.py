"""Test savollarini Word, Excel, TXT va CSV fayldan yuklash."""
import io

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse
from docx import Document
from docx.shared import Inches
from openpyxl import Workbook
from openpyxl.drawing.image import Image as SheetImage
from PIL import Image

from assessments import import_samples
from assessments.importing import read_file, read_text
from assessments.models import Question

from .helpers import BaseTest, full_course, mk_user


def png(color="blue"):
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), color).save(buf, "PNG")
    buf.seek(0)
    return buf


def upload(data, name):
    return SimpleUploadedFile(name, data)


def docx(*paragraphs, build=None):
    document = Document()
    for p in paragraphs:
        document.add_paragraph(*(p if isinstance(p, tuple) else (p,)))
    if build:
        build(document)
    out = io.BytesIO()
    document.save(out)
    return upload(out.getvalue(), "t.docx")


def xlsx(*rows, image_at=None):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    if image_at:
        book.active.add_image(SheetImage(png()), image_at)
    out = io.BytesIO()
    book.save(out)
    return upload(out.getvalue(), "t.xlsx")


def read(f):
    return read_file(f, lambda content, ext: f"/media/x{ext}")


def right(item):
    return [i for i, c in enumerate(item["choices"]) if c["is_correct"]]


class ParserTests(SimpleTestCase):
    def one(self, text):
        items = read_text(text)
        self.assertEqual(len(items), 1, items)
        return items[0]

    def test_samples_are_read_without_errors(self):
        for ext, (build, _) in import_samples.SAMPLES.items():
            items = read(upload(build(), f"namuna.{ext}"))
            self.assertEqual([x["errors"] + x["warnings"] for x in items], [[], [], []], ext)
            self.assertEqual([right(x) for x in items], [[1], [1], [0, 2]], ext)
            self.assertEqual([x["points"] for x in items], [1, 2, 1], ext)
            self.assertIn('<pre><code class="language-python">for i in range(3):\n    print(i)</code></pre>', items[1]["text"], ext)
            self.assertIn("len()", items[0]["explanation"], ext)

    def test_hemis_format(self):
        items = read_text("1. Birinchi?\n====\n#ha\n====\nyo'q\n++++\nIkkinchi?\n====\nbir\n====\n# ikki\n====\nuch\n+++++\n")
        self.assertEqual([right(x) for x in items], [[0], [1]])
        self.assertEqual(items[0]["text"], "<p>Birinchi?</p>")
        self.assertEqual(items[1]["choices"][1]["text"], "<p>ikki</p>")

    def test_options_on_one_line(self):
        item = self.one("1. 2+2?\nA) 3  B) 4  C) 5\nJavob: B")
        self.assertEqual([c["text"] for c in item["choices"]], ["<p>3</p>", "<p>4</p>", "<p>5</p>"])
        self.assertEqual(right(item), [1])

    def test_cyrillic_letters(self):
        self.assertEqual(right(self.one("1. Савол?\nА) бир\nБ) икки\nВ) уч\nЖавоб: Б")), [1])
        self.assertEqual(right(self.one("1. Савол?\nА) бир\nВ) икки\nС) уч\nJavob: C")), [2])

    def test_questions_without_numbers(self):
        items = read_text("Birinchi savol?\nA) a\n*B) b\n\nIkkinchi savol?\n*A) a\nB) b")
        self.assertEqual([right(x) for x in items], [[1], [0]])

    def test_numbered_lines_inside_question_and_decimals_stay(self):
        item = self.one("1. Tartiblang:\n1. non\n2. suv\n3.14 nima?\nA) a\n*B) b")
        self.assertIn("2. suv", item["text"])
        self.assertIn("3.14 nima?", item["text"])

    def test_broken_questions_are_reported_not_dropped(self):
        items = read_text("1. Javobsiz?\nA) a\nB) b\n2. Xato harf?\nA) a\nB) b\nJavob: E\n3. Bitta variant?\n*A) a\n4. Yaxshi?\n*A) a\nB) b")
        self.assertEqual([bool(x["errors"]) for x in items], [True, True, True, False])
        self.assertIn("«E»", items[1]["errors"][0])

    def test_html_in_questions_stays_text(self):
        item = self.one("1. <p> tegi nima?\n*A) <script>x</script>\nB) `<b>`")
        self.assertIn("&lt;p&gt; tegi", item["text"])
        self.assertIn("&lt;script&gt;", item["choices"][0]["text"])
        self.assertIn("<code>&lt;b&gt;</code>", item["choices"][1]["text"])

    def test_code_block_keeps_option_like_lines(self):
        item = self.one('1. Nima chiqadi?\n```python\nprint("""\nA) x  B) y\n""")\n```\n*A) a\nB) b')
        self.assertEqual(len(item["choices"]), 2)
        self.assertIn("A) x  B) y", item["text"])

    def test_txt_encodings(self):
        text = "1. Савол?\n*A) ҳа\nB) йўқ"
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            self.assertIn("ҳа", read(upload(text.encode(encoding), "t.txt"))[0]["choices"][0]["text"], encoding)
        self.assertIn("Савол", read(upload("1. Савол?\n*A) да\nB) нет".encode("cp1251"), "t.txt"))[0]["text"])

    def test_word_automatic_numbering_and_bold_answer(self):
        def build(d):
            for q in ("Birinchi?", "Ikkinchi?"):
                d.add_paragraph(q, style="List Number")
                for i, o in enumerate(("bir", "ikki")):
                    d.add_paragraph().add_run(f"{'AB'[i]}) {o}").bold = i == 1
        items = read(docx(build=build))
        self.assertEqual([x["where"] for x in items], ["1-savol", "2-savol"])
        self.assertEqual([right(x) for x in items], [[1], [1]])
        self.assertIn("qalin", items[0]["warnings"][0])

    def test_word_images_in_question_and_option(self):
        def build(d):
            d.add_paragraph("1. Rasmda nima?")
            d.add_picture(png(), width=Inches(1))
            d.add_paragraph("*A) ").add_run().add_picture(png("red"), width=Inches(1))
            d.add_paragraph("B) boshqa")
        item = read(docx(build=build))[0]
        self.assertEqual(item["errors"], [])
        self.assertIn('<img src="/media/x.png"', item["text"])
        self.assertIn("<img", item["choices"][0]["text"])

    def test_word_superscript_monospace_and_table(self):
        def build(d):
            p = d.add_paragraph("1. x")
            p.add_run("2").font.superscript = True
            for line in ("def f():", "    return 1"):
                d.add_paragraph().add_run(line).font.name = "Consolas"
            d.add_paragraph("*A) a")
            d.add_paragraph("B) b")
        text = read(docx(build=build))[0]["text"]
        self.assertIn("x<sup>2</sup>", text)
        self.assertIn("<pre><code>def f():\n    return 1</code></pre>", text)

        def table(d):
            t = d.add_table(rows=2, cols=4)
            for r, row in enumerate((["Savol", "To'g'ri javob", "Muqobil javob", "Muqobil javob"], ["Poytaxt?", "Toshkent", "Buxoro", "Xiva"])):
                for c, value in enumerate(row):
                    t.cell(r, c).text = value
        item = read(docx(build=table))[0]
        self.assertEqual((right(item), len(item["choices"])), ([0], 3))

    def test_excel_answer_forms_numbers_and_image(self):
        head = ["№", "Savol", "A", "B", "C", "To'g'ri javob"]
        items = read(xlsx(head, [1, "2+2?", 3, 4.0, 5, "B"], [2, "3+3?", 6, 7, 8, 6], [3, "?", "x", "y", "z", 2], [4, "Mantiq?", True, False, None, "A"], image_at="B2"))
        self.assertEqual([right(x) for x in items], [[1], [0], [1], [0]])
        self.assertEqual(items[0]["choices"][1]["text"], "<p>4</p>")
        self.assertEqual(len(items[3]["choices"]), 2)
        self.assertIn("<img", items[0]["text"])

    def test_csv_with_semicolon(self):
        items = read(upload("Savol;A;B;Javob\nBir?;ha;yo'q;A\n".encode(), "t.csv"))
        self.assertEqual(right(items[0]), [0])

    def test_bad_files_give_clear_errors(self):
        for f in (upload(b"x", "a.doc"), upload(b"x", "a.pdf"), upload(b"x", "a.docx"), upload(b"x", "a.xlsx"), upload(b"x", "a.exe"),
                  upload(b"", "a.txt"), xlsx(["bir", "ikki"])):
            with self.assertRaises(ValidationError, msg=f.name):
                read(f)


class ImportFlowTests(BaseTest):
    def setUp(self):
        self.teacher = mk_user("t1", "teacher")
        self.ctx = full_course(self.teacher)
        self.quiz = self.ctx.quiz1
        self.url = reverse("assessments:question_import", args=[self.quiz.pk])
        self.preview = reverse("assessments:question_import_preview", args=[self.quiz.pk])
        self.login(self.teacher)

    def test_nothing_saved_until_confirmed(self):
        before = self.quiz.questions.count()
        resp = self.client.post(self.url, {"file": upload(import_samples.docx(), "t.docx")})
        self.assertRedirects(resp, self.preview)
        self.assertEqual(self.quiz.questions.count(), before)
        self.assertRedirects(self.client.post(self.preview, {"pick": ["0", "2"]}), self.quiz.get_absolute_url())
        new = list(self.quiz.questions.all())[before:]
        self.assertEqual([q.kind for q in new], [Question.Kind.SINGLE, Question.Kind.MULTIPLE])
        self.assertEqual(new[0].choices.get(is_correct=True).text, "<p>len()</p>")
        self.assertRedirects(self.client.get(self.preview), self.url)      # qayta yuborib ikki marta qo'shib bo'lmaydi

    def test_broken_question_cannot_be_forced(self):
        before = self.quiz.questions.count()
        self.client.post(self.url, {"text": "1. Javobsiz?\nA) a\nB) b"})
        self.assertContains(self.client.post(self.preview, {"pick": ["0"]}), "To&#x27;g&#x27;ri javob belgilanmagan")
        self.assertEqual(self.quiz.questions.count(), before)

    def test_duplicates_competency_and_images(self):
        self.client.post(self.url, {"text": "1. Savol 1\n*A) a\nB) b\nKompetensiya: a\n2. Yangi?\n*A) a\nB) b\nKompetensiya: Yo'q narsa"})
        items = self.client.get(self.preview).context["items"]
        self.assertTrue(items[0]["duplicate"])
        self.assertFalse(items[1]["duplicate"])
        self.assertEqual(items[0]["competency_id"], self.ctx.comps[0].pk)
        self.assertIn("kursda yo'q", items[1]["warnings"][0])
        self.client.post(self.url, {"file": xlsx(["Savol", "A", "B", "Javob"], ["Rasm?", "a", "b", "A"], image_at="A2")})
        self.assertContains(self.client.get(self.preview), "/uploads/rich/")

    def test_errors_and_permissions(self):
        self.assertContains(self.client.post(self.url, {}), "Fayl tanlang")
        self.assertContains(self.client.post(self.url, {"file": upload(b"x", "a.doc")}), ".docx qilib saqlang")
        self.assertEqual(self.client.get(reverse("assessments:question_import_sample", args=["exe"])).status_code, 404)
        self.login(mk_user("t2", "teacher"))
        for url in (self.url, self.preview):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.login(mk_user("s1"))
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
