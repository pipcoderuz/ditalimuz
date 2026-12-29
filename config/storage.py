"""Static fayllar manzili: fayl mazmuni o'zgarsa, manzili ham o'zgaradi (`tailwind.css?v=3f2a…`).

Shuning uchun yangilanishdan keyin brauzer eski CSS yoki JS'ni keshdan ishlatmaydi. DEBUG=True va False da bir xil ishlaydi.
"""
import hashlib
import os
from functools import lru_cache

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import StaticFilesStorage


@lru_cache(maxsize=1024)
def _digest(files):
    """files — (yo'l, o'zgargan vaqti, hajmi) lar: fayl o'zgarmaguncha qayta o'qilmaydi."""
    md5 = hashlib.md5(usedforsecurity=False)
    for path, _mtime, _size in files:
        with open(path, "rb") as f:
            md5.update(f.read())
    return md5.hexdigest()[:12]


class VersionedStaticFilesStorage(StaticFilesStorage):
    def url(self, name):
        url = super().url(name)
        if not name or "?" in name or "#" in name:
            return url
        # Loyihadagi va STATIC_ROOT dagi nusxa: nginx ikkinchisini bersa, collectstatic'dan keyin ham manzil yangilanadi
        paths = {finders.find(name), self.path(name) if self.location else None}
        files = []
        for path in sorted(p for p in paths if p and os.path.isfile(p)):
            st = os.stat(path)
            files.append((path, st.st_mtime_ns, st.st_size))
        return f"{url}?v={_digest(tuple(files))}" if files else url
