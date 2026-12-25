"""Saytdagi doimiy yozuvlar (tugma, sarlavha, menyu nomlari). Admin ularni «Yozuvlar» sahifasida o'zgartiradi.

Shablonda: {% load design_tags %}{% txt "login.title" %}. Yangi yozuv qo'shish uchun uni shu ro'yxatga kiritish kifoya —
u admin sahifasida o'zi paydo bo'ladi. Bazada faqat o'zgartirilgan yozuvlar saqlanadi.
"""

# (bo'lim, [(kalit, qayerda ko'rinadi, standart matn), ...])
TEXT_GROUPS = [
    ("Tepa qism va profil menyusi", [
        ("header.login", "Tepadagi kirish tugmasi", "Kirish"),
        ("header.register", "Tepadagi ro'yxatdan o'tish tugmasi", "Ro'yxatdan o'tish"),
        ("menu.profile", "Profil menyusi: o'z sahifasi", "Profilim"),
        ("menu.settings", "Profil menyusi: sozlamalar", "Profil sozlamalari"),
        ("menu.panel", "Profil menyusi: boshqaruv (faqat admin)", "Boshqaruv"),
        ("menu.logout", "Profil menyusi: chiqish", "Chiqish"),
    ]),
    ("Kirish va ro'yxatdan o'tish", [
        ("login.title", "Kirish oynasi sarlavhasi", "Tizimga kirish"),
        ("login.subtitle", "Kirish sahifasi izohi", "Hisobingizga kiring"),
        ("login.username", "Login maydoni nomi", "Login"),
        ("login.password", "Parol maydoni nomi", "Parol"),
        ("login.button", "Kirish tugmasi", "Kirish"),
        ("login.forgot", "Parolni tiklash havolasi", "Parolni unutdingizmi?"),
        ("login.no_account", "Hisobi yo'qlarga savol", "Hisobingiz yo'qmi?"),
        ("login.register_link", "Hisobi yo'qlarga havola", "Ro'yxatdan o'ting"),
        ("register.title", "Ro'yxatdan o'tish sarlavhasi", "Ro'yxatdan o'tish"),
        ("register.subtitle", "Ro'yxatdan o'tish izohi", "Talaba yoki o'qituvchi sifatida"),
        ("register.button", "Ro'yxatdan o'tish tugmasi", "Ro'yxatdan o'tish"),
        ("register.note", "Ro'yxatdan o'tish ostidagi eslatma",
         "Talabalar darhol kira oladi. O'qituvchi arizasini administrator tasdiqlagandan keyin tizimga kirish mumkin bo'ladi."),
    ]),
    ("Bosh sahifa raqamlari", [
        ("stats.courses", "«Sayt statistikasi» bloki", "kurs"),
        ("stats.students", "«Sayt statistikasi» bloki", "talaba"),
        ("stats.teachers", "«Sayt statistikasi» bloki", "o'qituvchi"),
    ]),
    ("Panel (kirgandan keyingi birinchi sahifa)", [
        ("home.greeting", "Salomlashish so'zi, keyin ism chiqadi", "Salom,"),
        ("home.my_courses", "Talaba: kurslar sarlavhasi", "Mening kurslarim"),
        ("home.continue", "Talaba: kurs tugmasi", "Davom etish"),
        ("home.leaderboard", "Talaba: reyting tugmasi", "🏆 Reyting"),
        ("home.my_stats", "Talaba: statistika tugmasi", "📊 Statistikam"),
        ("home.my_growth", "Talaba: o'sish tugmasi", "📈 O'sishim"),
        ("home.no_courses", "Talaba: kursi yo'q bo'lsa", "Hali hech qaysi kursga yozilmagansiz."),
        ("home.browse", "Talaba: kurslarga o'tish tugmasi", "Kurslarni ko'rish"),
        ("home.badges", "Talaba: yutuqlar sarlavhasi", "Yutuqlarim"),
        ("home.no_badges", "Talaba: yutuq yo'q bo'lsa", "Hozircha yutuqlar yo'q — birinchi mavzudan boshlang!"),
        ("home.suggestions", "Talaba: tavsiya sarlavhasi", "Yangi kurslar"),
        ("home.new_course", "O'qituvchi: yangi kurs kartasi", "Yangi kurs yaratish"),
        ("home.pending_count", "O'qituvchi: tekshiriladigan ishlar soni ostida", "tekshirilishi kutilayotgan ish"),
        ("home.flags_count", "O'qituvchi: plagiat soni ostida", "plagiat ogohlantirishi"),
        ("home.courses", "O'qituvchi: kurslar sarlavhasi", "Kurslar"),
        ("home.pending", "O'qituvchi: tekshiriladigan ishlar sarlavhasi", "Tekshirilishi kutilayotgan ishlar"),
        ("home.all_checked", "O'qituvchi: tekshiriladigan ish yo'q bo'lsa", "Hammasi tekshirilgan 🎉"),
        ("home.no_course", "O'qituvchi: kurs yo'q bo'lsa", "Kurs yo'q."),
    ]),
    ("Kurslar ro'yxati", [
        ("courses.title", "Sahifa sarlavhasi", "Kurslar"),
        ("courses.new", "Yangi kurs tugmasi", "+ Yangi kurs"),
        ("courses.search", "Qidiruv maydonidagi yozuv", "Kurs qidirish..."),
        ("courses.empty", "Kurs topilmasa", "Kurslar topilmadi."),
        ("courses.enrolled", "Belgi: yozilgan kurs", "Yozilgansiz"),
        ("courses.finished", "Belgi: tugagan kurs", "Tugagan"),
        ("courses.soon", "Belgi: boshlanmagan kurs", "Tez orada"),
        ("courses.draft", "Belgi: chop etilmagan kurs", "Qoralama"),
    ]),
    ("Forum, xabarlar va bildirishnomalar", [
        ("forum.title", "Forum sarlavhasi", "Forum — savol-javob"),
        ("forum.new", "Yangi savol tugmasi", "+ Yangi savol"),
        ("forum.empty", "Forumda savol bo'lmasa", "Savollar yo'q."),
        ("inbox.title", "Xabarlar sarlavhasi", "💬 Xabarlar"),
        ("inbox.rooms", "Suhbatlar ro'yxati sarlavhasi", "Suhbatlar"),
        ("inbox.empty", "Suhbat bo'lmasa", "Hali suhbatlar yo'q."),
        ("inbox.off", "Chat o'chirilganda chiqadigan xabar", "Chat administrator tomonidan vaqtincha o'chirilgan."),
        ("notifications.title", "Bildirishnomalar sarlavhasi", "🔔 Bildirishnomalar"),
        ("notifications.read_all", "Hammasini o'qilgan qilish tugmasi", "Hammasini o'qilgan deb belgilash"),
        ("notifications.empty", "Bildirishnoma bo'lmasa", "Bildirishnomalar yo'q."),
    ]),
    ("Statistika, talabalar va reyting", [
        ("overview.title", "Statistika sarlavhasi", "📊 Umumiy statistika"),
        ("students.title", "Talabalarim sahifasi sarlavhasi", "Talabalarim"),
        ("students.empty", "Talaba bo'lmasa", "Hali kursingizga yozilgan talaba yo'q."),
        ("plagiarism.title", "Plagiat sahifasi sarlavhasi", "Plagiat nazorati"),
        ("leaderboard.title", "Reyting sarlavhasi", "🏆 Reyting doskasi"),
    ]),
    ("Profil", [
        ("profile.title", "Profil sozlamalari sarlavhasi", "Profil sozlamalari"),
        ("profile.save", "Saqlash tugmasi", "Saqlash"),
        ("profile.view", "Profilni ko'rish tugmasi", "Profilni ko'rish"),
        ("profile.password", "Parolni almashtirish tugmasi", "Parolni almashtirish"),
    ]),
    ("Xato sahifalari", [
        ("error.403", "Ruxsat bo'lmaganda", "Bu sahifaga kirish huquqingiz yo'q."),
        ("error.404", "Sahifa topilmaganda", "Sahifa topilmadi."),
        ("error.home", "Bosh sahifaga tugmasi", "Bosh sahifaga"),
    ]),
]

DEFAULTS = {key: default for _, rows in TEXT_GROUPS for key, _, default in rows}


def get_text(key, request=None):
    """Admin yozgan matn, bo'lmasa standart matn. Bir so'rovda baza bir marta o'qiladi."""
    default = DEFAULTS[key]          # noma'lum kalit — dasturchi xatosi, darhol ko'rinsin
    from .models import SiteText

    if request is None:
        return SiteText.objects.filter(key=key).values_list("value", flat=True).first() or default
    if not hasattr(request, "_site_texts"):
        request._site_texts = dict(SiteText.objects.values_list("key", "value"))
    return request._site_texts.get(key) or default
