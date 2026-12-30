# di-talim.uz — LMS platformasi (Django · Tailwind · Flowbite · Channels)

Dasturlashni o'rgatish va kasbiy kompetensiyalarni baholash LMS'i: progressiv o'qitish, avtomatik testlar,
rubrikali baholash, code review, plagiat nazorati, **real-time chat**, statistika, gamifikatsiya, sertifikat
va **kodsiz boshqariladigan dizayn**.

## Ishga tushirish (development)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo        # demo kurs, foydalanuvchilar, chat yozishmasi (ixtiyoriy)
python manage.py runserver        # ASGI (Daphne) — WebSocket/chat shu bilan ishlaydi
```

http://127.0.0.1:8000 · Demo hisoblar (faqat sinov uchun, production'da o'zgartiring):
`admin/admin12345` · `teacher/teacher12345` · `student1…student5/student12345` · `teacher2` (tasdiq kutayotgan o'qituvchi).

> **Oldingi versiyadan o'tish:** migratsiyalar ketma-ket (`python manage.py migrate`). Eski DM (`Message`) yangi chatga
> ko'chirilmaydi; mavjud yozilishlar uchun «kursni boshlagan vaqt» faoliyatdan avtomatik tiklanadi.
> Mavzu chatlari bitta kurs chatiga birlashtiriladi, mavzu fayli fayllar ro'yxatiga ko'chiriladi: `migrate` dan oldin bazadan nusxa oling.
> Toza boshlash uchun `db.sqlite3` ni o'chirib, `migrate` va `seed_demo` ni qayta ishga tushiring.

## Sakkiz talab qanday bajarilgan

1. **Real-time chat** — WebSocket (Django Channels). Xabar sahifani yangilamasdan darhol ko'rinadi (sinovda ikki brauzer
   orasida ≈0,1 s). Boshqa sahifada bo'lganda ham jonli bildirishnoma (toast) va navbar hisoblagichi. WebSocket uzilsa —
   avtomatik HTTP zaxira yo'li (3 s) va qayta ulanish. Xabarlar oddiy matn (HTML sifatida ishlamaydi).
2. **Dizayn** — Tailwind CSS 3 + Flowbite, yorug'/qorong'i rejim, telefon, planshet va kompyuterga moslashuv (talaba, o'qituvchi va admin sahifalari 320, 390, 768, 1024 va 1440 px
   kenglikda Chromium'da tekshirilgan). Menyu kompyuterda doim ko'rinib turadi (bir qatorga sig'masa, logotip ostidagi alohida qatorda), telefon va planshetda ☰ ichida; keng jadvalga `tbl-stack` klassi berilsa, telefonda karta bo'ladi.
   Admin paneli — **django-unfold** (siz «django-fold» deganda shuni nazarda tutgan bo'lsangiz kerak).
   **Kodlar highlight qilinadi**: code review'da (Pygments, qatorma-qator, ko'p qatorli docstring ham to'g'ri), mavzu matnidagi
   kod bloklarida va test savollaridagi kod parchalarida.
3. **Bitta sodda boshqaruv** (`/boshqaruv/`, chap menyuli): umumiy sahifada e'tibor kerak ishlar, keyin foydalanuvchilar, **menyu**,
   **yozuvlar** (tugma, sarlavha, rol nomlari, xabar va bildirishnomalar, ro'yxati `design/text_catalog.py` da), sahifa bloklari, rang va logotip, chat va o'qitish sozlamalari.
   Barcha jadvallar `Kengaytirilgan boshqaruv` (Unfold) da qoladi. Kodsiz o'zgaradi: sayt nomi/logotip/favicon/**asosiy rang**/qorong'i rejim;
   **navbar elementlari** (qo'shish, o'chirish, tartiblash, ochiladigan menyu, ichki sahifa yoki havola, kimga ko'rinishi,
   xabar hisoblagichi); **sahifa bloklari** (hero, kartalar, matn, bosqichlar, savol-javob, statistika, chaqiruv, e'lon, forma —
   bosh sahifa, panel, tepa e'lon va pastki qismda; kimga va qaysi vaqtda ko'rinishi); **forma elementlari** — mustaqil
   formalar (`/forma/<slug>/`), shuningdek ro'yxatdan o'tish va profil formalariga qo'shimcha maydonlar (matn, son, sana,
   ro'yxat, ko'p tanlov, belgi…; talaba/o'qituvchi uchun alohida majburiylik). Javoblar admin panelida.
4. **Umumiy statistika** menyusi (`/statistika/`, navbarda): admin — butun platforma, o'qituvchi — o'z kurslari, talaba — o'z kursi bitta oynada. Har kursda «Kurs statistikasi»: kim qayerda, filtrlar (jinsi, guruhi, holati), kompetensiyalar o'sishi, CSV.
   Kartalar, oylar bo'yicha grafik, kurslar jadvali, talabalar jadvali, filtrlar (kurs, **kursni boshlagan sana oralig'i**, holat),
   CSV (Excel) eksport. Har bir talaba uchun batafsil sahifa: yozilgan → **boshlagan** → modullar bo'yicha yo'l → yakunlagan.
5. **Kurs va modul sanalari ixtiyoriy.** Sana qo'ymasangiz — kurs doim ochiq. Statistika uchun muhim bo'lgani — talaba
   kursni **qachon boshlagani** (`started_at`: birinchi faoliyat — mavzu, test, topshiriq) va oxirgi faoliyati.
6. **Rich text editor** — TipTap 3 (MIT, bepul): sarlavha, ro'yxat, jadval, kod bloki (til tanlash bilan), rasm yuklash/joylash,
   rangli ramlar, ikki ustun (kod yonida rasm), matn rangi, YouTube, havola, tekislash, belgilash. Test savoli va javob variantlari
   ham shu muharrirda yoziladi. Rasmlar yuklashdan oldin kichraytiriladi, EXIF bo'yicha buriladi, GPS ma'lumoti o'chiriladi. Sayt va admin panelida ishlaydi. Kiritilgan HTML **tozalanadi** (nh3): `<script>`,
   `onclick`, `javascript:`, begona iframe va xavfli `style` olib tashlanadi — saqlashda ham, ko'rsatishda ham.
7. **Kurs yakuni**: yakuniy **test**, yakuniy **loyiha**, **ikkalasi** yoki **hech biri** — qaysi birini qo'shsangiz, shu(lar)dan
   o'tilganda kurs yakunlanadi va sertifikat beriladi (ikkalasi bo'lsa — natijalar o'rtachasi). Hech biri bo'lmasa — barcha
   modullar tugagach.
   Savollarni **fayldan yuklash** ham mumkin: Word, Excel, TXT, CSV (raqamli va HEMIS ko'rinishi, kod va rasmlar bilan); avval ko'rib
   chiqiladi, keyin tasdiqlanadi. Namuna fayllar yuklash sahifasida.
8. **Mavzu ichida test, topshiriq va savol** (ochiq savol: matnli javob, o'qituvchi qo'lda baholaydi). Talaba mavzu sahifasida
   har biri bo'yicha **bahosini ko'radi** («Mening baholarim») va **shu yerning o'zida chatda yozishadi**. Majburiy elementlardan
   o'tmaguncha mavzuni tugatib bo'lmaydi. **Chat kimga borishini admin belgilaydi**: `Boshqaruv → Chat javobgarlari` — har kurs
   uchun javobgar o'qituvchi/adminlar (bo'sh qolsa — kurs o'qituvchisi). Chatni butunlay o'chirish ham mumkin.
   Chapda ochiladigan **kurs menyusi**: modullar, mavzular, modul testlari va kurs yakuni (yopiqlari qulf bilan).
   Dars materiali tagida **topshiriqlar menyusi** (1-, 2-, 3-topshiriq…): har birining o'z chati va **5 yulduzli bahosi** bor.
   O'qituvchi va admin ishlarni alohida **«Baholash» bo'limida** (`/baholash/`) ko'radi: chapda tekshirish navbati, savollar va
   kurs filtri, o'rtada talabalar, o'ngda ish, bahosi va real-time chati. Baho yulduz yoki aniq ball bilan qo'yiladi (5 yulduz — maksimal
   ball; topshiriqda ball rubrika mezonlariga vazniga mos taqsimlanadi). Test avtomatik baholanadi.
   - **Kursga kirish**: yozilgan talaba kursni ochsa, chap menyuli o'qish sahifasiga, navbatdagi mavzusiga tushadi (`/kurslar/<slug>/oqish/`).
   - **Baholanadigan javob** topshiriq yoki savol ostidagi alohida qutidan, sahifadan chiqmasdan yuboriladi (`assessments/answers.py`): matn, kod va
     10 tagacha fayl yoki ZIP, har biri `MAX_ZIP_MB` gacha. O'qituvchi baholaguncha talaba javobini o'zgartira oladi, o'tolmasa qayta yuboradi.
   - **Topshiriq chati faqat savol uchun**: undagi matn, fayl va kod hech qachon baholanmaydi.
   - **To'g'ri javob** (ixtiyoriy): o'qituvchi topshiriq yoki savolga namunaviy matn, kod va fayl biriktiradi. U baholash paytida faqat o'qituvchiga ko'rinadi.
   - **Tez baholash**: ko'p yoziladigan izohlar saqlab qo'yiladi va bir bosishda qo'yiladi; baho saqlangach keyingi kutayotgan ish o'zi ochiladi. Tugmalar: 1–5 yulduz, Shift+1–9 tayyor izoh, C izoh, Ctrl+Enter saqlash, N keyingisi, J/K ro'yxat bo'ylab.
   - **Talaba sifatida ko'rish** (`courses/preview.py`): kurs vaqtinchalik talaba nomidan ko'rsatiladi, hech narsa saqlanmaydi. Nashrdan oldin **kamchiliklar ro'yxati** (`courses/readiness.py`) chiqadi. Yangi kurs doim qoralama bo'lib ochiladi.
   - **Kurs bo'yicha umumiy chat yo'q**: savol topshiriqning o'z chatida, qolgani «Biz bilan aloqa»da yoziladi (eski kurs yozishmalari bazada turadi, saytda ko'rinmaydi).
   - **Mavzu fayllari** bir nechta bo'lishi mumkin.
   - **Muddat** mavzu topshirig'ida kun, hafta yoki oy bilan beriladi va har talaba uchun mavzuni birinchi ochgan vaqtidan hisoblanadi.
     Modul va yakuniy topshiriqlarda muddat avvalgidek sana bilan.
   - **Ballar**: har bir savol, test va topshiriq 100 balldan (rubrika mezonlari yig'indisi ham 100). Mavzu bali — undagi elementlar
     o'rtachasi, baholanmagani 0 hisoblanadi; kurs bali — mavzular o'rtachasi (`courses/points.py`). `migrate` eski ballarni 100 ga keltiradi.
   - **Chatdagi yangi javob** qo'ng'iroqchaga tushadi (bir suhbatdan bitta), bosilsa talaba o'sha mavzu sahifasidagi chatga o'tadi.

**Biz bilan aloqa** (`/aloqa/`) — istalgan foydalanuvchi istalgan masalada sayt administratorlari bilan yozishadigan real-time chat («Xabarlar» o'rnida).
Administrator bitta oynada hammaga javob beradi: o'qilmaganlar tepada, har birining kursi, hozir faolligi va oxirgi faollik vaqti ko'rinadi.
O'qilgan holat adminlar uchun umumiy. Shu sahifaning o'zida (⚙️): chatni o'chirish, belgilangan vaqtda o'zi o'chishi, jim turgan suhbatning o'zi yopilishi
(javobsiz savol yopilmaydi); suhbat yonida: yopish, bir kishini muddatli yoki muddatsiz bloklash. Muddatlar so'rov paytida tekshiriladi, cron kerak emas.
Bu saytdagi yagona umumiy yozishma: talaba boshqa talabaga ham, o'qituvchiga ham shaxsiy yoza olmaydi. Topshiriq bo'yicha savollar topshiriqning o'z chatida qoladi,
javob va baholar talabaga «Bildirishnomalar» menyusida ko'rinadi. Forumda talabalar bir-biriga yoza olgani uchun u standart holatda yopiq;
kerak bo'lsa, `/boshqaruv/` dagi «O'qitish va chat» sahifasida «Forum yoqilgan» belgilanadi (savollar bazada saqlanib turadi).
`migrate` administrator bilan eski shaxsiy yozishmalarni shu yerga ko'chiradi; o'qituvchi bilan yozilganlari bazada qoladi, saytda ko'rinmaydi. Kodi: `community/support.py`, `support_views.py`, `assets/src/support.js`.

**Kurs yaratish va tahrirlash.** `Kurslar → + Yangi kurs`, keyin «Modul va mavzular» sahifasi: modul va mavzuni nomini yozib qo'shish, sudrab
(yoki ↑ ↓ bilan) tartiblash, mavzuni boshqa modulga o'tkazish, nashr qilish/yashirish, nusxa olish. O'chirishdan oldin nima yo'qolishi ko'rsatiladi.
Kurs formasining maydonlarini administrator `/boshqaruv/kurs-formasi/` da sozlaydi: qo'shish, turini o'zgartirish, tartiblash, olib tashlash va qaytarish.
Qo'shimcha maydonlar qiymati `Course.extra_data` da turadi; maydon olib tashlansa yoki turi o'zgarsa ham saqlangan ma'lumot o'chmaydi.

**Yopiq kurs va talaba qo'shish.** «Faqat taklif bilan» belgilangan kurs katalog, sitemap va tavsiyalarda chiqmaydi, begonaga ochilmaydi (`Course.can_view`, `Course.objects.visible_to`; hammaga ko'rinadigan ro'yxatlarda `Course.objects.public()`).
Talaba «Talabalar» → «Talaba qo'shish» sahifasidagi havola yoki QR kod orqali (`courses/invites.py`) yoki Excel/CSV ro'yxatdan (`courses/roster.py`) qo'shiladi. Kursga qo'shishning yagona yo'li: `courses/people.py`, `admit()`.

**Kurs e'lonlari.** `/kurslar/<kurs>/elonlar/`: butun kursga yoki bitta guruhga, talaba javob yoza olmaydi (`courses/announcements.py`).

**Ochiq katalog va sinov darsi.** `/kurslar/` va nashr qilingan har bir kursning tavsifi, dasturi va o'qituvchisi kirmagan odamga ham ko'rinadi (`courses/catalog.py`).
Filtrlar kurs formasining maydonlaridan olinadi: `/boshqaruv/kurs-formasi/` da ro'yxat maydoniga «Kurslar katalogida filtr bo'lsin» belgilansa bas («Yo'nalish» va «Daraja» tayyor turadi).
O'qituvchi «Modul va mavzular» sahifasida bitta mavzuni sinov darsi qiladi: matni, videosi va fayllari hammaga ochiladi, test va topshiriqlar yopiq qoladi (`courses/access.py`, `trial_open()`).
Kurs formasidagi biriktirilgan fayllar mehmonga ko'rsatilmaydi. Telegram uchun havola rasmi `/kurslar/<slug>/rasm.jpg` o'zi chiziladi (`courses/share_image.py`), Google uchun `/sitemap.xml` va `/robots.txt` bor.

**Reyting** statistikadagi 100 ballik kurs bali bilan bir xil hisoblanadi (`courses/points.py`); ball teng bo'lsa, ko'proq mavzu tugatgan talaba yuqorida turadi.

**Sertifikat va fikr.** Sertifikatdagi QR kod uning tekshirish sahifasini ochadi. Kursni tugatgan talaba 1 dan 5 gacha baho va qisqa fikr qoldiradi;
o'qituvchi va administrator uni kurs statistikasidagi «Fikrlar» bo'limida ko'radi.

**Talabalar va guruhlar.** Kursni boshqarish sahifasidagi «Talabalar» va «Guruhlar va o'qituvchilar» bo'limlari (`courses/people.py`).
Kursga bir nechta o'qituvchi qo'shiladi; «Guruhlar o'qituvchilarga bo'linsin» yoqilsa, har biri faqat o'z guruhi bilan ishlaydi, o'chiq bo'lsa hamma hamma bilan.
Guruhsiz yoki o'qituvchisiz qolgan talaba asosiy o'qituvchida qoladi. Kim qaysi talabani ko'rishi bitta joyda: `courses/access.py`, `visible_enrollments()`.
Chiqarilgan talaba qayta yozila oladi, bloklanganini faqat o'qituvchi qaytaradi. Ikkalasida ham sababi yoziladi, ishlari va baholari o'chirilmaydi.

**Plagiat nazorati** (`/plagiat/`) — savol, mavzu, modul va yakuniy topshiriqlarda, testlarda emas. Odatda o'chiq: «Sozlash» sahifasida yoki savol/topshiriq
formasida yoqiladi, yoqilganda yuborib bo'lingan ishlar ham tekshiriladi. Kod, matn, Word va ZIP ichidagi fayllar solishtiriladi; o'zgaruvchi nomini almashtirish,
izoh qo'shish va alifboni o'zgartirish yordam bermaydi, topshiriq shartidagi matn hisobga kirmaydi. PDF va rasm faqat aynan bir xil bo'lsa topiladi. Ikki ish yonma-yon,
o'xshash joylari bir xil rangda ko'rsatiladi; 3 va undan ko'p ish guruh bo'ladi: tanlangan ishning har bir joyi nechta talabada borligi rang bilan bilinadi.
Guruhlar o'qituvchilarga bo'lingan bo'lsa, juftlikni ikki talabadan birini baholaydigan o'qituvchi ko'radi.
Foiz — ishning o'xshash qismi, chegarasi `Boshqaruv` sozlamalarida. Kodi: `assessments/similarity.py`, `plagiarism.py`, `plagiarism_views.py`.

Oldingi talablar (progressiv o'qitish va uning admin tugmasi, kirish testi, rubrika, code review, ZIP/GitHub topshirish,
plagiat, o'sish analitikasi, nishonlar, reyting, forum, bildirishnomalar, o'qituvchini tasdiqlash, sertifikat, read-only) saqlangan.

## Production

```bash
# .env: DEBUG=False, SECRET_KEY=<uzun kalit>, ALLOWED_HOSTS=di-talim.uz, CSRF_TRUSTED_ORIGINS=https://di-talim.uz,
#       DB_* (PostgreSQL), REDIS_URL=redis://localhost:6379/0
#       EMAIL_HOST, EMAIL_PORT=587, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, DEFAULT_FROM_EMAIL  (parolni tiklash va emailni tasdiqlash xatlari)
python manage.py migrate && python manage.py collectstatic --noinput
daphne -b 0.0.0.0 -p 8000 config.asgi:application      # HTTP + WebSocket
```
- **Redis majburiy** (bir nechta jarayon/server bo'lsa chat shu orqali ishlaydi). Redis'siz faqat bitta jarayonda ishlaydi.
- `DEBUG=False` da `SECRET_KEY` berilmasa sayt ishga tushmaydi. `EMAIL_HOST` berilmasa parolni tiklash xatlari yuborilmaydi (konsolga chiqadi).
- **Yangilash:** `sudo deploy/yangilash.sh` (quyida «Yangilash, zaxira va xatolar»).
- CSS/JS manzilida fayl mazmunidan olingan versiya bor (`tailwind.css?v=…`, `config/storage.py`): fayl o'zgarsa manzil ham o'zgaradi,
  brauzer keshini tozalash kerak emas.
- Static fayllarni WhiteNoise beradi (yoki nginx, quyida). `media/` (avatar, topshiriq, rasmlar) — nginx orqali.
- Nginx'da rasm va fayllar uchun: `client_max_body_size 100m;` (standart 1 MB — katta fayllar rad etiladi; bir xabarda bir nechta fayl ketishi mumkin) va
  `location /media/ { alias /loyiha/media/; }` (bo'lmasa yuklangan rasmlar ko'rinmaydi). `private_media/` ni nginx'da ochmang.
- Tashrifchining manzili: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` (bo'lmasa parol urinishlari faqat login bo'yicha cheklanadi).
- Nginx'da WebSocket'ni o'tkazing: `proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade";`
- Static'ni nginx bersa: `location /static/ { alias /loyiha/staticfiles/; expires 30d; add_header Cache-Control "public"; }`. Uzoq kesh xavfsiz,
  chunki manzilda versiya bor; lekin har yangilashda `collectstatic` shart (nginx faqat `staticfiles/` dagi nusxani beradi).
- HTTPS yoqing (`DEBUG=False` da yo'naltirish va HSTS yoqiladi).

### Yangilash, zaxira va xatolar

```bash
sudo deploy/yangilash.sh        # yangi kod, paketlar, zaxira nusxa, migrate, collectstatic, restart, tekshiruv
```
- Birinchi marta (skript serverda hali yo'q): `cd /loyiha && git fetch origin && git show origin/master:deploy/yangilash.sh > /tmp/yangilash.sh && sudo bash /tmp/yangilash.sh`.
- Sayt faqat bazaga o'zgarish kirsa qisqa to'xtaydi. Migratsiya xato bersa yoki yangi kod ishga tushmasa, baza ham, kod ham eski holiga qaytadi.
- Saytning systemd xizmati o'zi topiladi; topilmasa `.env` ga `SITE_SERVICE=nomi` yoziladi. `deploy/ditalim-*` xizmat va taymerlarini ham shu skript o'rnatadi.
- **Zaxira:** har kuni 03:00 da `/var/backups/ditalim` ga (`BACKUP_DIR`): baza, `media/`, `private_media/`, `.env`. Oxirgi 7 kun va undan oldingi 4 haftadan bittadan
  saqlanadi (`BACKUP_DAYS`, `BACKUP_WEEKS`). O'zgarmagan fayl qayta joy egallamaydi. Qo'lda: `python manage.py backup` (sayt foydalanuvchisi nomidan).
- Nusxa shu serverning o'zida turadi: disk ishdan chiqsa, u ham yo'qoladi. Vaqti-vaqti bilan boshqa joyga ko'chiring, masalan o'z kompyuteringizdan
  `rsync -a root@server:/var/backups/ditalim/ ditalim-zaxira/`. Ichida bazaning hammasi va maxfiy kalitlar bor, begonaga bermang.
- **Tiklash:** `python manage.py restore_backup` nusxalarni ko'rsatadi, `python manage.py restore_backup 2026-12-29_030000` tiklaydi (avval saytni to'xtating).
  Undan keyin bazaga yozilgani yo'qoladi, keyin yuklangan fayllar esa qoladi.
- **Xatolar:** serverda chiqqan har bir xato `Boshqaruv → Server holati` da ko'rinadi, yangisi haqida adminlarga bildirishnoma boradi (`ops/errors.py`). Tashqi xizmat ishlatilmaydi.
- **GitHub:** har bir PR'da testlar o'zi ishlaydi (`.github/workflows/tests.yml`).

### Yopiq fayllar va kirish himoyasi

- Talaba ishlari, dars fayllari, videolar, chat va javob fayllari `private_media/` da turadi va `/fayl/…` orqali faqat ruxsati bor odamga beriladi (`ops/files.py`):
  ish — egasi va uni baholaydigan o'qituvchiga, dars fayli — shu mavzuni ocha oladigan odamga. Muharrir rasmlari, avatar va muqovalar `media/` da ochiq qoladi.
- Katta videolarni Python o'rniga nginx uzatishi uchun (ixtiyoriy): `.env` da `PRIVATE_MEDIA_ACCEL=/himoyalangan/`, nginx'da
  `location /himoyalangan/ { internal; alias /loyiha/private_media/; }`. Nginx foydalanuvchisi shu papkani o'qiy olishi kerak.
- 5 ta noto'g'ri paroldan keyin 1, 5, 15 daqiqa kutiladi (`ops/guard.py`). Hisob bloklanmaydi, begona odam egasining kirishini to'sa olmaydi.
- Yangi hisobga takroriy email olinmaydi, email havola orqali tasdiqlanadi. Tasdiqlanmagani kirishga xalaqit bermaydi; `EMAIL_HOST` bo'lmasa so'ralmaydi.

### Kod tekshiruvchi (kod topshiriqlarini avtomatik baholash)

O'qituvchi topshiriq sahifasidagi «Avtomatik tekshirish» tugmasi orqali testlar yozadi (kiritiladigan ma'lumot va kutilgan natija). Talaba ishini
alohida jarayon tekshiradi (`manage.py run_code_checks`), sayt jarayoni talaba kodini hech qachon ishga tushirmaydi. Pullik xizmat kerak emas.
Tekshiruvchi o'rnatilmaguncha sayt avvalgidek ishlaydi, ishlarni o'qituvchi baholaydi.

```bash
sudo apt install bubblewrap                      # majburiy; ixtiyoriy tillar: nodejs, g++, default-jdk-headless
sudo deploy/yangilash.sh                         # deploy/ditalim-kod.service ni serverga moslab o'rnatadi va ishga tushiradi
sudo journalctl -u ditalim-kod -n 20             # «Himoya ishlayapti. Tillar: …» chiqishi kerak
```
- «Talabaga ko'rinadi» belgilangan testlar — ochiq misollar: talaba ishini yuborishdan oldin «Sinab ko'rish» bilan kodini faqat shu misollarda, bahosiz ishga
  tushiradi (`assessments/trials.py`). Kod o'sha tekshiruvchida, o'sha himoya bilan ishlaydi; tekshiruvchi to'xtagan bo'lsa tugma ko'rinmaydi.
- Himoya (`assessments/sandbox.py`): tarmoqsiz, sayt fayllari va `.env` ko'rinmaydigan bubblewrap muhiti, seccomp, vaqt, xotira, chiqish va jarayonlar
  chegarasi, systemd orqali jami 1 GB xotira. Har ishga tushganda himoya sinab ko'riladi, bittasi ishlamasa jarayon boshlanmaydi va sababini jurnalga yozadi.
- Faqat Linux x86_64. Ubuntu 23.10 va yangisida AppArmor bubblewrap'ni to'sishi mumkin, u holda jurnalda «bwrap: …» xatosi chiqadi va unga AppArmor profili kerak bo'ladi.

### Telegram xabarlari, muddat eslatmalari va haftalik xulosa

Token berilmaguncha hammasi o'chiq. Yoqilgach har kim «Telegram xabarlari» sahifasida (`/telegram/`) botni o'zi ulaydi va xabar turlarini tanlaydi.
Sayt xabarni navbatga yozadi, uni alohida jarayon (`manage.py run_telegram`) yuboradi: Telegram ishlamay qolsa ham sahifalar sekinlashmaydi.
Bot yangiliklarni o'zi so'rab turadi, webhook va sertifikat kerak emas; serverdan `api.telegram.org` ochiq bo'lsa kifoya.

```bash
# 1. Telegram'da @BotFather → /newbot → token
# 2. .env: TELEGRAM_BOT_TOKEN=<token>   SITE_URL=https://di-talim.uz   (xabardagi tugma ochadigan manzil)
# 3. Xizmatni deploy/yangilash.sh o'zi o'rnatadi. Token yozilgach sayt va xizmat qayta ishga tushiriladi (sayt xizmati nomi serverda boshqacha bo'lishi mumkin):
sudo systemctl restart SAYT_XIZMATI ditalim-telegram
sudo journalctl -u ditalim-telegram -n 20        # «Telegram xizmati ishlayapti.» chiqishi kerak
```
- `.env` o'zgargach saytning o'zini ham qayta ishga tushiring. Holati: `Boshqaruv → Telegram`. Kod yangilanganda uni `deploy/yangilash.sh` qayta ishga tushiradi.
- Eslatma muddatdan bir kun oldin (ikki kundan qisqa muddatda — yarmida), xulosa har dushanba boradi; 21:00 dan 9:00 gacha o'zi yozmaydi (`telegram/schedule.py`).
- Yangi bildirishnoma qo'shsangiz, `notify(..., kind=...)` da turini bering (`telegram/service.py`: `KINDS`), aks holda «news» hisoblanadi.
- Orqada qolayotganlar ro'yxati (`/orqada-qolganlar/`, kodi `analytics/behind.py`) tokensiz ham ishlaydi, tanlangan talabalarga shu yerdan birdaniga yoziladi.

## Frontend (Tailwind/Flowbite/editor) qayta yig'ish — ixtiyoriy
Yig'ilgan fayllar `static/dist/` da tayyor, Node kerak emas. Shablonga yangi Tailwind klass qo'shsangiz:
```bash
npm install && npm run build      # tailwind.css, app.js, rich-editor.js, flowbite, chart.js
```
Asosiy rang CSS o'zgaruvchilari (`--p-50…950`) orqali admin tomonidan beriladi — uni o'zgartirish uchun qayta yig'ish kerak emas.

## Sayt tillari: o'zbekcha va ruscha

- O'zbekcha matnlar yangi lotin alifbosida (ö, ğ, ş, ç) chiqadi. Kod va bazada ular odatdagi yozuvda (o', g', sh, ch) turadi, sahifaga chiqishda `design/alphabet.py` o'tkazadi.
- Til yuqori qismdagi tugma bilan almashadi (`/til/`), cookie va foydalanuvchi hisobida saqlanadi (`design/language.py`). Standart til — o'zbekcha.
- Ruscha matnlar: «Yozuvlar» ro'yxatidagilar `design/text_ru.py` da (kalit bo'yicha), qolgan `{% tr "..." %}` va `tr("...")` matnlari `design/phrases_ru.py` da. Tarjimasi unutilgan matn testda ushlanadi.
- Admin yozgan menyu, blok va forma matnlarining ruschasi `/boshqaruv/tarjimalar/` sahifasida kiritiladi. Kurs va dars matnlari tarjima qilinmaydi va o'zgartirilmaydi.

## Saytda yurish
- Har sahifa tepasida «Orqaga» tugmasi va bosqichma-bosqich yo'l turadi. Yo'l `design/trail.py` da: yangi sahifa qo'shilsa, uni `PAGES` ga yozing (unutilsa test ushlaydi), saqlangach qaytib kirilmaydigan forma bo'lsa `FORMS` ga ham.
- «Orqaga» (`assets/src/trail.js`) kelgan sahifaga filtri va surilgan joyi bilan qaytaradi, formalarni tashlab o'tadi. Bekor qilish havolasiga `data-back` qo'yiladi.
- Kurs sahifalarining beshta yorlig'i va ularning ostidagi sahifalar (`COURSE_TABS`, `courses/templatetags/course_nav.py`): `{% course_tabs course "kalit" %}`. Rasmlar yangi oynada emas, sahifa ustida ochiladi (`assets/src/zoom.js`).
- Talabaning bosh sahifasidagi «Bugungi ishlar» — `courses/today.py`: 7 kun ichidagi muddatlar, qayta topshiriladiganlar va oxirgi 7 kundagi baholar.

## Testlar: javob saqlanishi, savollar banki, mashq

- Boshlangan test serverda turadi (`assessments/sessions.py`): har bir javob belgilangan zahoti saqlanadi, sahifa yangilansa yoki boshqa qurilmada ochilsa test
  qolgan vaqti bilan davom etadi. Vaqt tugasa saqlangan javoblar baholanadi va urinish hisoblanadi. Buning uchun alohida jarayon kerak emas: talaba, o'qituvchi
  yoki statistika sahifasi ochilganda vaqti tugagan testlar yopiladi.
- Test formasida «Savollarni aralashtirish» va «Javob variantlarini aralashtirish» (standart holatda o'chiq).
- Savollar banki (`/kurslar/<kurs>/savollar-banki/`): har kursning o'z banki, savollar mavzu, kompetensiya va qiyinlik bo'yicha. Test sahifasida «N ta tasodifiy savol» qoidasi
  qo'shiladi yoki savol testga nusxalanadi (nusxa keyin alohida tahrirlanadi).
- Xatolar ustida mashq: to'g'ri javoblari ochilgan testlardagi xato savollar. Bahoga ta'sir qilmaydi, natijasi kompetensiyalar o'sishi yonida ko'rinadi.

## Savat, qoralama, qayta hisoblash, alohida imkoniyat

- **Savat** (`courses/trash.py`): o'chirilgan modul, mavzu, test, topshiriq va ochiq savol 30 kun saqlanadi, kursning «Modul va mavzular → Savat» sahifasidan natijalari bilan qaytariladi. O'chirishdan oldin nechta natija ketishi ko'rsatiladi. `Model.objects` savatdagilarni ko'rmaydi, hammasi kerak bo'lsa `Model.everything`. Kursning o'zi va testdagi alohida savol savatga tushmaydi.
- **Qayta hisoblash** (`assessments/regrade.py`): savolning kaliti, turi yoki vazni o'zgarsa, kimning bali qanday o'zgarishi ko'rsatiladi va faqat o'qituvchi tasdiqlagach yoziladi. Bahoning har bir o'zgarishi `GradeChange` da: kim, qachon, nima sababdan.
- **Qoralama** (`courses/publishing.py`): yangi mavzu qoralama bo'ladi. `Topic.publish_at` bo'sh bo'lsa qoralama, kelajakda bo'lsa o'zi ochiladi. «Yangi dars» xabari ochilganda, 7:00 va 22:00 orasida boradi. Talabaga ko'rinadigan ro'yxatda `Topic.objects.live()` ishlatiladi. Kutilayotgan mavzusi bor, yakuniy ishi yo'q kurs yakunlanmaydi.
- **Alohida imkoniyat** (`Extension`): baholash oynasida bitta talabaga muddat uzaytiriladi yoki yana bir urinish beriladi. Muddat uchun `assignment.due_at(student)`, urinishlar uchun `quiz.attempts_allowed(student)` ishlatiladi.

## Darslardan qidirish, eslatmalar, maxfiylik

- `/qidiruv/` (`study/search.py`): talaba o'zi yozilgan kurslarning mavzu nomi va dars matnidan qidiradi. Mavzular faqat `CourseState` orqali olinadi; hali yopiq mavzu faqat nomi bo'yicha chiqadi.
- Dars yonidagi «Eslatmam» o'zi saqlanadi, hammasi `/eslatmalarim/` da. Eslatma o'qituvchi va administrator sahifalarida ko'rsatilmaydi.
- `/boshqaruv/maxfiylik/`: maxfiylik matni qoralama bo'lib turadi (`privacy/draft.py`). Administrator [qavs]dagi joylarni to'ldirib nashr qilgandan keyingina sahifa ochiladi va ro'yxatdan o'tishda
  rozilik so'raladi. Har nashr alohida saqlanadi, kim qaysi matnga rozi bo'lgani `Consent` da.
- «Hisobimni o'chirish» so'rovini administrator `/boshqaruv/ochirish-sorovlari/` da tasdiqlaydi yoki sababi bilan rad etadi. Hisob fayllari bilan o'chadi (`privacy/deletion.py`), zaxira nusxalarda esa ular eskirguncha qoladi.

## Qabul qilingan qarorlar
- Chat javobgarlari kursga biriktiriladi (talaba → kurs javobgarlari). Admin hamma chatni ko'ra oladi; javobgar etib
  tayinlanmagan (hatto kurs o'qituvchisi ham) kirmaydi.
- Mavzu darajasidagi element «majburiy» belgilansa, mavzuni tugatish uchun undan o'tish shart (progressiv rejimda).
- Ochiq savol: bitta javob; o'tmagan bo'lsa qayta yuborsa baho tozalanadi; o'tgandan keyin o'zgartirib bo'lmaydi.
- «Kursni boshlagan» = birinchi talaba faoliyati (o'qituvchining ko'rishi hisoblanmaydi).
- Statistikadagi «boshqa talabalar o'rtachasi» — talabaning o'zi hisobga olinmaydi.

## Testlar
`python manage.py test tests` — 979 ta test (chat WebSocket'lari, xavfsizlik, ruxsatlar, statistika, dizayn builder va boshqalar).
Bo'lib ishga tushirish: `tests.test_chat`, `tests.test_design`, `tests.test_stats`, …
