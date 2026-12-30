"""Maxfiylik sahifasining boshlang'ich QORALAMASI. Yurist yoki sayt egasi ko'rmagan: administrator tahrirlab, o'zi nashr qiladi.

[Kvadrat qavs] ichidagi joylarni sayt egasi to'ldiradi, to'ldirilmasa nashr qilib bo'lmaydi.
Asos: O'RQ-547 «Shaxsga doir ma'lumotlar to'g'risida» (https://lex.uz/docs/4396419), 17, 21, 23, 27-1 va 30-moddalar.
Bu matn saytda yangi alifboda chiqadi (design/alphabet.py), ruschasi alohida.
"""
UZ = """
<p>Bu sahifada sayt siz haqingizda qanday ma'lumot to'plashi, ular nima uchun kerakligi va ularni qanday o'chirtirish mumkinligi yozilgan.</p>
<h2>Ma'lumotlar egasi</h2>
<p>Ma'lumotlarga [tashkilot yoki tadbirkorning to'liq nomi, STIR] javob beradi. Manzil: [pochta manzili]. Savollar uchun: [email yoki telefon].</p>
<h2>Qanday ma'lumot to'planadi va nima uchun</h2>
<ul>
<li><strong>Ism, familiya, login va parol:</strong> hisobingizni ochish va sizni tanish uchun. Parolning o'zi saqlanmaydi, faqat uning xeshi turadi.</li>
<li><strong>Email:</strong> parolni tiklash va hisobingizga oid xatlar uchun.</li>
<li><strong>Telefon, rasm, GitHub nomi va o'zingiz haqingizda matn:</strong> ixtiyoriy, profilingiz uchun.</li>
<li><strong>Jins:</strong> ixtiyoriy, faqat o'qituvchi va administrator ko'radigan statistika uchun.</li>
<li><strong>O'qish ma'lumotlari:</strong> kurslar, ochilgan darslar, javoblar, yuborilgan fayllar, baholar va sertifikatlar. Ular o'qitish va baholash uchun kerak.</li>
<li><strong>Yozishmalar:</strong> kurs, topshiriq va «Biz bilan aloqa» chatidagi xabarlar. Ular savolingizga javob berish uchun kerak.</li>
<li><strong>Darslardagi shaxsiy eslatmalar:</strong> faqat o'zingiz uchun, ular boshqa foydalanuvchilarga ko'rsatilmaydi.</li>
<li><strong>Texnik ma'lumot:</strong> saytga oxirgi kirgan vaqtingiz va server jurnalidagi IP manzil. Ular xavfsizlik va nosozliklarni topish uchun kerak.</li>
<li><strong>Telegram:</strong> botni o'zingiz ulasangiz, xabar yuborish uchun Telegram raqamli identifikatoringiz saqlanadi.</li>
</ul>
<h2>Kim ko'radi</h2>
<p>Ishlaringiz va baholaringizni kursingiz o'qituvchilari va sayt administratorlari ko'radi. Ismingiz, rasmingiz, yutuqlaringiz va sertifikatlaringiz profilingizda saytga kirgan foydalanuvchilarga, ismingiz va balingiz kurs reytingida kursdoshlaringizga ko'rinadi. Sertifikat havolasini bilgan har kim sertifikatni ocha oladi.</p>
<p>Ma'lumotlaringiz sotilmaydi va reklama uchun berilmaydi. Telegram'ni ulasangiz, xabarlar Telegram orqali o'tadi. Darsdagi YouTube videosini ochsangiz, YouTube o'z qoidalari bo'yicha ma'lumot olishi mumkin.</p>
<h2>Qayerda va qancha saqlanadi</h2>
<p>Ma'lumotlar [server joylashgan mamlakat va xizmat ko'rsatuvchi nomi] serverida, hisobingiz ochiq turgan vaqt davomida saqlanadi. Zaxira nusxalar [zaxira nusxalar saqlanadigan muddat] ichida o'chiriladi.</p>
<h2>Cookie fayllari</h2>
<p>Sayt faqat o'zi ishlashi uchun kerakli cookie fayllardan foydalanadi: hisobga kirganingiz, tanlagan tilingiz va formalar himoyasi. Reklama uchun cookie yo'q.</p>
<h2>Sizning huquqlaringiz</h2>
<ul>
<li>Siz haqingizda qanday ma'lumot borligini bilish.</li>
<li>Ma'lumotni to'g'rilash. Uning ko'pini profil sozlamalarida o'zingiz o'zgartira olasiz.</li>
<li>Rozilikni qaytarib olish va hisobingizni o'chirishni so'rash: «Profil sozlamalari» sahifasidagi «Hisobimni o'chirish».</li>
<li>Vakolatli davlat organiga yoki sudga murojaat qilish.</li>
</ul>
<p>Hisob o'chirilganda natijalaringiz, ishlaringiz, yozishmalaringiz va sertifikatlaringiz ham o'chadi. So'rov [ko'rib chiqish muddati] ichida ko'rib chiqiladi.</p>
<h2>18 yoshga to'lmaganlar</h2>
<p>18 yoshga to'lmagan foydalanuvchi uchun rozilikni ota-onasi yoki vasiysi yozma ravishda beradi. [Rozilik qanday olinishi.]</p>
<h2>O'zgarishlar</h2>
<p>Bu matn o'zgarsa, sahifada yangi sana ko'rsatiladi.</p>
""".strip()

RU = """
<p>На этой странице написано, какие данные о вас собирает сайт, зачем они нужны и как попросить их удалить.</p>
<h2>Владелец данных</h2>
<p>За данные отвечает [полное название организации или предпринимателя, ИНН]. Адрес: [почтовый адрес]. Для вопросов: [email или телефон].</p>
<h2>Какие данные собираются и зачем</h2>
<ul>
<li><strong>Имя, фамилия, логин и пароль:</strong> чтобы создать аккаунт и узнавать вас. Сам пароль не хранится, хранится только его хеш.</li>
<li><strong>Email:</strong> для восстановления пароля и писем о вашем аккаунте.</li>
<li><strong>Телефон, фото, имя в GitHub и текст о себе:</strong> по желанию, для вашего профиля.</li>
<li><strong>Пол:</strong> по желанию, только для статистики, которую видят преподаватель и администратор.</li>
<li><strong>Данные об учёбе:</strong> курсы, открытые уроки, ответы, отправленные файлы, оценки и сертификаты. Они нужны для обучения и оценивания.</li>
<li><strong>Переписка:</strong> сообщения в чатах курса, задания и «Связь с нами». Они нужны, чтобы ответить на ваш вопрос.</li>
<li><strong>Личные заметки к урокам:</strong> только для вас, другим пользователям они не показываются.</li>
<li><strong>Технические данные:</strong> время последнего посещения и IP-адрес в журнале сервера. Они нужны для безопасности и поиска неполадок.</li>
<li><strong>Telegram:</strong> если вы сами подключите бота, хранится ваш числовой идентификатор Telegram для отправки сообщений.</li>
</ul>
<h2>Кто их видит</h2>
<p>Ваши работы и оценки видят преподаватели вашего курса и администраторы сайта. Имя, фото, достижения и сертификаты в профиле видят вошедшие на сайт пользователи, а имя и балл в рейтинге курса видят другие студенты этого курса. Сертификат может открыть любой, у кого есть ссылка на него.</p>
<p>Ваши данные не продаются и не передаются для рекламы. Если вы подключите Telegram, сообщения проходят через Telegram. Если вы откроете видео YouTube в уроке, YouTube может получить данные по своим правилам.</p>
<h2>Где и сколько хранятся</h2>
<p>Данные хранятся на сервере [страна размещения сервера и название провайдера], пока открыт ваш аккаунт. Резервные копии удаляются в течение [срок хранения резервных копий].</p>
<h2>Файлы cookie</h2>
<p>Сайт использует только те cookie, которые нужны для его работы: вход в аккаунт, выбранный язык и защита форм. Рекламных cookie нет.</p>
<h2>Ваши права</h2>
<ul>
<li>Узнать, какие данные о вас есть.</li>
<li>Исправить данные. Большую часть вы можете изменить сами в настройках профиля.</li>
<li>Отозвать согласие и попросить удалить аккаунт: «Удалить мой аккаунт» на странице «Настройки профиля».</li>
<li>Обратиться в уполномоченный государственный орган или в суд.</li>
</ul>
<p>Вместе с аккаунтом удаляются ваши результаты, работы, переписка и сертификаты. Запрос рассматривается в течение [срок рассмотрения].</p>
<h2>Пользователи младше 18 лет</h2>
<p>За пользователя младше 18 лет согласие в письменной форме даёт родитель или опекун. [Как получают согласие.]</p>
<h2>Изменения</h2>
<p>Если этот текст изменится, на странице появится новая дата.</p>
""".strip()
