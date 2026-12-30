"""Test savolini sahifada ko'rsatish: talabaga javob maydonlari, natijada esa to'g'ri javob va talabaniki.

Juftlash va tartiblashda variant id'si javobni ochib qo'yadi (juftlar bitta qatorda, id'lar to'g'ri tartibda turadi). Shuning uchun
talaba sahifasiga id o'rniga code() chiqadi, from_page() uni qaytarib id'ga aylantiradi va id'ning o'zini qabul qilmaydi.
"""
import random

from django.utils.crypto import salted_hmac

from design.bilingual import original, originals

from .grading import is_right, pairs_of, same_output, same_short


def code(choice):
    return salted_hmac("assessments.choice", str(choice.pk)).hexdigest()[:16]


@originals()
def shuffled(question):
    """Variantlarning tasodifiy tartibi. Tartiblash savolida u to'g'ri tartibning o'zi bo'lib qolmaydi."""
    rows = list(question.choices.all())
    ids = [c.pk for c in rows]
    random.shuffle(ids)
    if question.kind == question.Kind.ORDER and len({c.text for c in rows}) > 1:
        while is_right(question, ids):
            random.shuffle(ids)
    return ids


def from_page(question, values):
    """Sahifadan kelgan javob saqlanadigan ko'rinishga (grading.py) o'tadi."""
    if question.kind not in (question.Kind.MATCH, question.Kind.ORDER):
        return values
    ids = {code(c): c.pk for c in question.choices.all()}
    if question.kind == question.Kind.ORDER:
        return [ids[v] for v in values if v in ids]
    pairs = (v.partition(":") for v in values)
    return [f"{left}:{ids[right]}" for left, _, right in pairs if right in ids]


def prepare(question, order=(), answer=()):
    """assessments/_question_inputs.html uchun: shown — variantlar tartibi, chosen — talabaning saqlangan javobi."""
    rows, kinds = list(question.choices.all()), question.Kind
    place = {pk: i for i, pk in enumerate(order)}
    question.shown = sorted(rows, key=lambda c: place.get(c.pk, len(place)))
    question.chosen = answer
    if question.kind == kinds.ORDER:
        by_id = {c.pk: c for c in rows}
        moved = [by_id[pk] for pk in answer if pk in by_id]
        question.moved = bool(moved)            # tegilmagan ro'yxat javob hisoblanmaydi
        question.shown = moved + [c for c in question.shown if c not in moved] if moved else question.shown
        for c in question.shown:
            c.code = code(c)
    elif question.kind == kinds.MATCH:
        found, pairs = {c.pk: original(c, "match") for c in rows}, pairs_of(answer)
        options = {}
        for c in question.shown:                # bir xil yozilgan juft ro'yxatda bir marta chiqadi
            options.setdefault(original(c, "match"), {"text": c.match, "code": code(c)})
        question.options = list(options.values())
        question.shown = rows
        for c in rows:
            c.picked = options.get(found.get(pairs.get(c.pk)), {}).get("code", "")
    return question


def review(question, answer=None):
    """assessments/_answer_view.html uchun: to'g'ri javob va (answer berilgan bo'lsa) talabaning javobi yonma-yon."""
    rows, kinds, given = list(question.choices.all()), question.Kind, answer or []
    view = {"q": question, "asked": answer is not None}
    if question.kind in question.WRITE:
        text = next((x for x in given if isinstance(x, str)), "")
        same = same_output if question.kind == kinds.OUTPUT else lambda a, b: same_short(question, a, b)
        return {**view, "mode": "write", "code": question.kind == kinds.OUTPUT, "accepted": [c.text for c in rows], "mine": text,
                "ok": bool(text) and any(same(text, c.text) for c in rows)}
    by_id = {c.pk: c for c in rows}
    if question.kind == kinds.MATCH:
        pairs = pairs_of(given)
        for c in rows:
            other = by_id.get(pairs.get(c.pk))
            c.mine = other.match if other else ""
            c.ok = other is not None and original(other, "match") == original(c, "match")
        return {**view, "mode": "match", "rows": rows}
    if question.kind == kinds.ORDER:
        mine = [by_id[x] for x in given if isinstance(x, int) and x in by_id]
        return {**view, "mode": "order", "rows": rows,
                "mine": [{"text": c.text, "ok": i < len(rows) and original(rows[i], "text") == original(c, "text")} for i, c in enumerate(mine)]}
    for c in rows:
        c.mine = c.pk in given
    return {**view, "mode": "choose", "rows": rows}
