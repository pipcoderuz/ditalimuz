"""O'zbekcha matnni yangi lotin alifbosiga o'tkazish: o' → ö, g' → ğ, sh → ş, ch → ç.

O'RQ-1184-son qonun (2026-yil 21-oktabr) bo'yicha to'rtta harf almashadi; «ng» va tutuq belgisi (ta'lim) o'zgarmaydi.
Kod va bazadagi matnlar eski yozuvda qoladi, almashtirish faqat sahifaga chiqayotganda bajariladi.
"""
import re
from functools import lru_cache

LETTERS = {"o": "ö", "O": "Ö", "g": "ğ", "G": "Ğ", "sh": "ş", "Sh": "Ş", "SH": "Ş", "ch": "ç", "Ch": "Ç", "CH": "Ç"}
APOSTROPHES = "'‘’ʻʼ`"
PAIR = re.compile(rf"([oOgG])[{APOSTROPHES}]|(sh|Sh|SH|ch|Ch|CH)")
# Bo'laklar: {qiymat} belgisi, manzil, email, @login va so'zlar. Faqat so'zlar o'zgaradi
TOKEN = re.compile(rf"\{{\w+\}}|https?://\S+|\S+@\S+|@\w+|/[\w-]+/\S*|\b[\w-]+(?:\.[\w-]+)+|[^\W\d_]+(?:[{APOSTROPHES}][^\W\d_]*)*")
# O'zbekcha so'zda «w» ham, «h»siz «c» ham bo'lmaydi: ular bo'lsa, so'z chet tilida
FOREIGN = re.compile(r"[wW]|[cC](?![hH])")
FOREIGN_WORDS = {
    "shift", "push", "refresh", "hash", "bash", "shell", "flash", "crash", "publish", "stylesheet", "english",
    "dashboard", "chrome", "touch", "tech", "chatgpt", "machine", "benchmark", "chart", "sharepoint", "photoshop",
}
# «Django'ga», «Go'da»: chet nomidagi «o»dan keyingi belgi harf emas, qo'shimchani ajratadi
SUFFIXED = re.compile(rf"^(?:Go|\w*(?:ngo|video|repo|demo|logo|studio|audio|radio|info|pro))[{APOSTROPHES}](?:ni|ga|da|dan|ning|dagi|si)$", re.I)
TAG = re.compile(r"(<[^>]*>)")


def _word(match):
    word = match[0]
    if not word[0].isalpha() or "." in word or "@" in word or word.startswith("http"):
        return word
    if FOREIGN.search(word) or SUFFIXED.match(word) or re.split(rf"[{APOSTROPHES}]", word)[0].lower() in FOREIGN_WORDS:
        return word
    return PAIR.sub(lambda m: LETTERS[m[1] or m[2]], word)


@lru_cache(maxsize=4096)
def to_new(text):
    return TOKEN.sub(_word, text)


def to_new_html(html):
    """HTML ichida faqat matn o'zgaradi: teglar, havolalar va kod (<pre>, <code>) o'z holicha qoladi."""
    html = html.replace("&#x27;", "'").replace("&#39;", "'")
    out, code = [], 0
    for part in TAG.split(html):
        if part.startswith("<"):
            if re.match(r"<(pre|code)\b", part):
                code += 1
            elif re.match(r"</(pre|code)>", part):
                code -= 1
            out.append(part)
        else:
            out.append(part if code else to_new(part))
    return "".join(out)
