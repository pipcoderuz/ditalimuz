"""O'qituvchi yuklab oladigan namuna fayllar. Testlar shu namunalar xatosiz o'qilishini tekshiradi."""
import io

TEXT = """1. Python'da ro'yxat uzunligini qaysi funksiya qaytaradi?
A) size()
*B) len()
C) count()
D) length()
Izoh: len() ro'yxat, matn va lug'at uchun ham ishlaydi.

2. Quyidagi kod nima chiqaradi?
```python
for i in range(3):
    print(i)
```
A) 1 2 3
B) 0 1 2
C) 0 1 2 3
Javob: B
Ball: 2

3. Qaysilari o'zgarmas (immutable) turlar?
A) tuple
B) list
C) str
D) dict
Javob: A, C
"""

HEADER = ["Savol", "Kod", "Kod tili", "A", "B", "C", "D", "To'g'ri javob", "Ball", "Kompetensiya", "Izoh"]
ROWS = [
    ["Python'da ro'yxat uzunligini qaysi funksiya qaytaradi?", "", "", "size()", "len()", "count()", "length()", "B", 1, "",
     "len() ro'yxat, matn va lug'at uchun ham ishlaydi."],
    ["Quyidagi kod nima chiqaradi?", "for i in range(3):\n    print(i)", "python", "1 2 3", "0 1 2", "0 1 2 3", "", "B", 2, "", ""],
    ["Qaysilari o'zgarmas (immutable) turlar?", "", "", "tuple", "list", "str", "dict", "A, C", 1, "", ""],
]


def txt():
    return b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode()      # BOM: Bloknot va Excel harflarni to'g'ri ochadi


def xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    sheet = book.active
    sheet.title = "Savollar"
    for row in [HEADER] + ROWS:
        sheet.append(row)
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="4F46E5")
    for column, width in zip("ABCDEFGHIJK", (46, 34, 11, 18, 18, 18, 18, 15, 8, 20, 40)):
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def docx():
    from docx import Document

    document = Document()
    for line in TEXT.rstrip().split("\n"):
        document.add_paragraph(line).paragraph_format.space_after = 0
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


SAMPLES = {
    "docx": (docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "xlsx": (xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "txt": (txt, "text/plain; charset=utf-8"),
}
