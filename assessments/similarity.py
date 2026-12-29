"""Matn va kodlarning o'xshashligini topish. Bazaga bog'liq emas: faqat matnlar bilan ishlaydi (baza tomoni — plagiarism.py).

1. Matn so'zlarga, kod belgilarga (token) bo'linadi. Kodda nomlar «I», sonlar «N», satrlar «S» deb olinadi: o'zgaruvchi nomini almashtirish
   yordam bermaydi. Kod izohlari hisobga olinmaydi. Matnda eski va yangi alifbo farqi yo'qoladi.
2. Ketma-ket K ta token boshqa ishda ham bo'lsa, shu tokenlar o'xshash hisoblanadi.
3. Foiz = o'xshash tokenlar / ishning hamma tokenlari. Sahifada belgilangan joylar aynan shu tokenlar, shuning uchun foiz va belgi mos keladi.
4. Topshiriq shartida berilgan matn va kod hisobga kirmaydi.
"""
import re
import zlib
from dataclasses import dataclass, field
from itertools import accumulate

CODE, TEXT = "code", "text"
K = {CODE: 10, TEXT: 3}                 # ketma-ket nechta token mos kelishi kerak
MIN_TOKENS = {CODE: 40, TEXT: 12}       # bundan qisqa ish solishtirilmaydi: tasodifan bir xil chiqishi mumkin
MAX_TOKENS = 12_000                     # bitta ishdan ko'pi bilan
MAX_CANDIDATES = 20

KEYWORDS = set(
    """and as assert async await break case catch class const continue def default del do elif else enum except extends
    false final finally float for from function global goto if implements import in instanceof int interface is lambda let
    long namespace new none not null or package pass print private protected public raise return self short static string
    struct super switch synchronized this throw throws true try typeof using var void volatile while with yield main
    args str list dict set tuple range len input output cls bool char double byte boolean object system
    out println printf scanf cout cin std endl include define""".split()
)
CODE_RE = re.compile(
    r"""(?P<string>\"\"\"(?s:.*?)\"\"\"|'''(?s:.*?)'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')"""
    r"""|(?P<comment>/\*(?s:.*?)\*/|<!--(?s:.*?)-->|//[^\n]*|\#(?!\s*(?:include|define|ifn?def|endif|pragma)\b|[0-9a-fA-F]{3,8}\b)[^\n]*)"""
    r"""|(?P<name>[^\W\d]\w*)|(?P<number>\d[\w.]*)|(?P<symbol>[^\s\w])"""
)
WORD_RE = re.compile(r"[^\W_]+(?:['‘’ʻʼ`´][^\W_]+)*['‘’ʻʼ`´]?")
APOSTROPHES = re.compile("['‘’ʻʼ`´]")


def _normal_word(word):
    word = APOSTROPHES.sub("'", word.lower())
    for old, new in (("o'", "ö"), ("g'", "ğ"), ("sh", "ş"), ("ch", "ç")):
        word = word.replace(old, new)
    return word.replace("'", "")


@dataclass
class Token:
    norm: str
    start: int
    end: int


def tokenize(text, kind):
    if kind == TEXT:
        return [Token(_normal_word(m[0]), m.start(), m.end()) for m in WORD_RE.finditer(text)]
    out = []
    for m in CODE_RE.finditer(text):
        if m.lastgroup == "comment":
            continue
        low = m[0].lower()
        norm = {"string": "S", "number": "N", "symbol": m[0]}.get(m.lastgroup) or (low if low in KEYWORDS else "I")
        out.append(Token(norm, m.start(), m.end()))
    return out


def grams(norms, kind):
    """Har bir o'rindan boshlanadigan K ta token xeshi. Matn va kod xeshlari bir-biriga tushmaydi."""
    k = K[kind]
    return [zlib.crc32(f"{kind} {' '.join(norms[i:i + k])}".encode()) for i in range(len(norms) - k + 1)]


@dataclass
class Part:
    """Ishning bitta fayli yoki matni."""

    name: str
    text: str
    kind: str = CODE
    tokens: list = field(init=False)
    grams: list = field(init=False)

    def __post_init__(self):
        self.tokens = tokenize(self.text, self.kind)
        self._hash()

    def _hash(self):
        self.grams = grams([t.norm for t in self.tokens], self.kind)

    def raw(self, t):
        return self.text[self.tokens[t].start:self.tokens[t].end]

    def cut(self, limit):
        if len(self.tokens) > limit:
            self.tokens = self.tokens[:limit]
            self.text = self.text[:self.tokens[-1].end] + "\n…"
            self._hash()
        return self


def build_parts(items):
    """[(nom, matn, tur)] -> [Part]; MAX_TOKENS dan ortig'i tashlab yuboriladi."""
    parts, left = [], MAX_TOKENS
    for name, text, kind in items:
        if left <= 0:
            break
        part = Part(name, text, kind).cut(left)
        if part.tokens:
            parts.append(part)
            left -= len(part.tokens)
    return parts


# ------------------------------------------------------------------ Tez solishtirish (saqlangan iz bo'yicha)
def runs(gs, k, found):
    """`found` dagi xeshlar qoplagan tokenlarning uzluksiz oraliqlari: [boshi, oxiri)."""
    start = end = None
    for i, g in enumerate(gs):
        if g in found:
            if end is None or i > end:
                if end is not None:
                    yield start, end
                start = i
            end = i + k
    if end is not None:
        yield start, end


class Print:
    """Ishning izi. `rows` — har bir qism uchun (tur, tokenlar soni, [xesh]); `skip` — topshiriq shartidagi xeshlar, ular hisobga kirmaydi."""

    def __init__(self, rows, skip=frozenset()):
        self.rows, self.grams, self.total, self.size = [], set(), 0, 0.0
        for kind, n, gs in rows:
            k, before = K[kind], None
            if skip and not skip.isdisjoint(gs):
                hidden = bytearray(n)
                for start, end in runs(gs, k, skip):
                    hidden[start:end] = b"\1" * (end - start)
                before = [0, *accumulate(hidden)]       # before[i] — i-tokengacha nechta token shartdan olingan
                gs = [None if g in skip else g for g in gs]
            left = n - (before[-1] if before else 0)
            self.rows.append((k, gs, before))
            self.grams.update(gs)
            self.total += left
            self.size += left / MIN_TOKENS[kind]
        self.grams.discard(None)

    @property
    def comparable(self):
        return self.size >= 1

    def share_in(self, other):
        """Shu ishning necha foizi `other` da ham bor."""
        same = 0
        for k, gs, before in self.rows:
            for start, end in runs(gs, k, other.grams):
                same += end - start - (before[end] - before[start] if before else 0)
        return round(100 * same / self.total, 1) if self.total else 0.0


def rows_of(parts):
    return [(p.kind, len(p.tokens), p.grams) for p in parts]


def compare(a, b):
    """(a ning necha foizi b da bor, b ning necha foizi a da bor)."""
    if a.grams.isdisjoint(b.grams):
        return 0.0, 0.0
    return a.share_in(b), b.share_in(a)


# ------------------------------------------------------------------ Batafsil solishtirish (sahifada belgilash uchun)
@dataclass
class Block:
    """`mine[part]` dagi [start, end) tokenlar `other[target_part]` ning target o'rnidan boshlab takrorlanadi."""

    part: int
    start: int
    end: int
    target_part: int
    target: int
    color: int = 0


def find_blocks(mine, other, skip=frozenset()):
    """mine ishidagi o'xshash joylar. Belgilangan tokenlar to'plami `Print.share_in` hisoblagani bilan bir xil."""
    index = {}
    for pn, part in enumerate(other):
        for i, g in enumerate(part.grams):
            index.setdefault(g, []).append((pn, i))
    blocks = []
    for pn, part in enumerate(mine):
        gs, k = part.grams, K[part.kind]
        hidden = {t for start, end in runs(gs, k, skip) for t in range(start, end)}
        i = done = 0
        while i < len(gs):
            if gs[i] not in index or gs[i] in skip:
                i += 1
                continue
            best = (0, 0, 0)
            for on, j in index[gs[i]][:MAX_CANDIDATES]:
                theirs, n = other[on].grams, 0
                while i + n < len(gs) and j + n < len(theirs) and gs[i + n] == theirs[j + n] and gs[i + n] not in skip:
                    n += 1
                best = max(best, (n, on, j), key=lambda x: x[0])
            length, on, j = best
            start, end = max(i, done), i + length + k - 1
            # shartdagi tokenlar belgilanmaydi: blok ular ustida bo'linadi
            run = start
            for t in range(start, end + 1):
                if t == end or t in hidden:
                    if t > run:
                        blocks.append(Block(pn, run, t, on, j + run - i))
                    run = t + 1
            done, i = end, i + length
    return blocks


MIN_LINK = 3        # bundan qisqa bo'lak alohida juftlik emas, qo'shni juftlik rangini oladi


def _diagonals(a, b, skip):
    """Ikkala ishdagi eng uzun bir xil ketma-ketliklar: [(tokenlar soni, matni ham bir xil tokenlar, a qismi, o'rni, b qismi, o'rni)]"""
    index, out = {}, []
    for pn, part in enumerate(b):
        for j, g in enumerate(part.grams):
            if g not in skip:
                index.setdefault(g, []).append((pn, j))
    for pn, part in enumerate(a):
        gs = part.grams
        for i, g in enumerate(gs):
            for on, j in index.get(g, ())[:MAX_CANDIDATES]:
                other = b[on]
                if i and j and gs[i - 1] == other.grams[j - 1] and gs[i - 1] not in skip:
                    continue                    # uzunroq ketma-ketlikning o'rtasi
                n = 1
                while i + n < len(gs) and j + n < len(other.grams) and gs[i + n] == other.grams[j + n] and gs[i + n] not in skip:
                    n += 1
                n += K[part.kind] - 1
                exact = sum(part.raw(i + t) == other.raw(j + t) for t in range(n))
                out.append((n, exact, pn, i, on, j))
    return sorted(out, key=lambda d: (-d[0], -d[1], d[2:]))


def pair_blocks(a, b, skip=frozenset(), colors=6):
    """Ikkala ishning bloklari; bir-biriga mos joylar bir xil rangda. Avval eng uzun ketma-ketliklar juftlanadi, har bir token bir marta.

    Belgilangan tokenlar to'plami baribir find_blocks niki: bir joy ikkinchi ishda bir marta, bunda ikki marta bo'lsa, ikkalasi ham belgilanadi."""
    links = ({}, {})                             # tomon: {(qism, token): (juftlik raqami, ikkinchi ishdagi (qism, token))}
    pairs = 0
    for n, _, pn, i, on, j in _diagonals(a, b, skip):
        free = [(pn, i + t) not in links[0] and (on, j + t) not in links[1] for t in range(n)] + [False]
        start = 0
        for t, ok in enumerate(free):
            if ok:
                continue
            if t - start >= MIN_LINK:
                pairs += 1
                for x in range(start, t):
                    links[0][pn, i + x] = (pairs, (on, j + x))
                    links[1][on, j + x] = (pairs, (pn, i + x))
            start = t + 1
    # ranglar chap ishdagi tartib bo'yicha: yonma-yon turgan ikki juftlik rangi har xil
    order = {}
    for key in sorted(links[0]):
        order.setdefault(links[0][key][0], len(order) % colors)

    def side(mine, theirs, own, opposite):
        blocks = []
        for found in find_blocks(mine, theirs, skip):
            for t in range(found.start, found.end):
                target = (found.target_part, found.target + t - found.start)
                pair, target = own.get((found.part, t)) or (opposite.get(target, (0,))[0], target)
                last = blocks[-1] if blocks else None
                color = order.get(pair, 0)
                if (last and last.part == found.part and last.end == t and last.color == color
                        and (last.target_part, last.target + t - last.start) == target):
                    last.end = t + 1
                else:
                    blocks.append(Block(found.part, t, t + 1, *target, color))
        return blocks

    return side(a, b, *links), side(b, a, links[1], links[0])
