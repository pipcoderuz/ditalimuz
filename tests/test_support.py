"""«Biz bilan aloqa»: foydalanuvchi ↔ administratorlar chati, yopish, bloklash, o'chirish, faollik va eski yozishmalarni ko'chirish."""
import importlib
from datetime import timedelta

from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings, User
from community import chat, support
from community.models import ChatMessage, ChatReadState, ChatRoom, Notification, SupportChat
from community.routing import websocket_urlpatterns

from .helpers import BaseTest, enroll, full_course, mk_user

PAGE = reverse("community:support")


class SupportBase(BaseTest):
    def setUp(self):
        self.admin, self.admin2, self.teacher = mk_user("boss", "admin"), mk_user("boss2", "admin"), mk_user("t1", "teacher")
        self.s1, self.s2 = mk_user("s1"), mk_user("s2")
        self.course = full_course(self.teacher).course
        enroll(self.course, self.s1)

    def write(self, user, text="Savol", sender=None):
        return chat.send_message(support.room_for(user), sender or user, text)

    def set(self, **fields):
        s = PlatformSettings.get()
        for k, v in fields.items():
            setattr(s, k, v)
        s.save()

    def idle(self, user, hours):
        SupportChat.objects.filter(room__student=user).update(last_message_at=timezone.now() - timedelta(hours=hours))

    def desk(self, query="", user=None):
        self.login(user or self.admin)
        return self.client.get(PAGE + query)

    def names(self, query=""):
        return [r["person"].username for r in self.desk(query).context["rows"]]


class AccessTests(SupportBase):
    def test_everyone_has_one_own_chat_with_admins(self):
        for user in (self.s1, self.s2, self.teacher):
            self.login(user)
            room = self.client.get(PAGE).context["room"]
            self.assertEqual((room.kind, room.student), ("support", user))
            self.assertEqual(self.client.get(PAGE).context["room"], room)
        self.client.logout()
        self.assertEqual(self.client.get(PAGE).status_code, 302)

    def test_only_owner_and_admins_reach_the_room(self):
        room = support.room_for(self.s1)
        for user, ok in ((self.s1, True), (self.admin, True), (self.admin2, True), (self.s2, False), (self.teacher, False)):
            self.login(user)
            self.assertEqual(self.client.get(reverse("community:chat_history", args=[room.pk])).status_code, 200 if ok else 403, user)
            self.assertEqual(self.client.post(reverse("community:chat_send", args=[room.pk]), {"body": "salom"}).status_code, 200 if ok else 403, user)
        self.assertEqual(chat.participant_ids(room), {self.s1.pk, self.admin.pk, self.admin2.pk})

    def test_admin_actions_need_admin(self):
        for user in (self.s1, self.teacher):
            self.login(user)
            for url in (reverse("community:support_action", args=[self.s2.pk, "bloklash"]), reverse("community:support_settings")):
                self.assertEqual(self.client.post(url).status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.client.get(reverse("community:support_settings")).status_code, 405)
        self.assertEqual(self.client.post(reverse("community:support_action", args=[self.s1.pk, "boshqa"])).status_code, 404)

    def test_old_addresses_and_write_buttons_lead_here(self):
        self.login(self.s1)
        self.assertRedirects(self.client.get("/xabarlar/"), PAGE)
        self.assertRedirects(self.client.get(reverse("community:start_chat", args=[self.admin.pk])), PAGE)
        room = support.room_for(self.s1)
        self.assertRedirects(self.client.get(reverse("community:chat_room", args=[room.pk])), PAGE)
        self.login(self.admin)
        for url in (reverse("community:start_chat", args=[self.s1.pk]), reverse("community:open_room", args=[room.pk])):
            self.assertRedirects(self.client.get(url), f"{PAGE}?suhbat={self.s1.pk}")


class UnreadTests(SupportBase):
    def test_read_and_answered_are_shared_by_admins(self):
        self.write(self.s1)
        self.write(self.s1, "Yana")
        self.assertEqual([support.unread_count(u) for u in (self.admin, self.admin2, self.s1, self.teacher)], [1, 1, 0, 0])
        self.write(self.s1, "Javob", sender=self.admin)
        self.assertEqual([support.unread_count(u) for u in (self.admin, self.admin2, self.s1)], [0, 0, 1])
        self.assertFalse(support.room_for(self.s1).support.waiting)
        self.login(self.s1)
        self.assertContains(self.client.get(reverse("home")), "data-msg-badge")
        self.client.get(reverse("community:chat_history", args=[support.room_for(self.s1).pk]))
        self.assertEqual(support.unread_count(self.s1), 0)
        self.assertFalse(Notification.objects.exists())                     # menyudagi son yetadi, qo'ng'iroqcha takrorlanmaydi

    def test_unread_first_then_waiting_then_newest(self):
        s3, s4 = mk_user("s3"), mk_user("s4")
        for user in (self.s1, self.s2, s3, s4):
            self.write(user)
        self.write(s4, "Javob", sender=self.admin)
        chat.mark_read(self.admin, support.room_for(self.s2))                # o'qildi, lekin javob berilmadi
        self.assertEqual(self.names(), ["s3", "s1", "s2", "s4"])
        self.assertEqual(self.names("?holat=kutmoqda"), ["s3", "s1", "s2"])


class DeskTests(SupportBase):
    def test_row_and_card_show_courses_and_activity(self):
        self.write(self.s1, "Sertifikat qachon?")
        page = self.desk(f"?suhbat={self.s1.pk}")
        self.assertContains(page, "📚 Kurs")
        self.assertContains(page, "Sertifikat qachon?")
        self.assertContains(page, "Hali saytga kirmagan")
        User.objects.filter(pk=self.s1.pk).update(last_seen=timezone.now())
        self.assertContains(self.desk(f"?suhbat={self.s1.pk}"), "● Hozir faol")
        User.objects.filter(pk=self.s1.pk).update(last_seen=timezone.now() - timedelta(days=40))
        at = timezone.localtime(timezone.now() - timedelta(days=40))
        self.assertContains(self.desk(f"?suhbat={self.s1.pk}"), f"Oxirgi faollik: {at:%d.%m.%Y %H:%M}")

    def test_search_and_course_filter(self):
        self.write(self.s1)
        self.write(self.s2)
        self.assertEqual(self.names(f"?kurs={self.course.pk}"), ["s1"])
        page = self.desk("?q=test")
        self.assertEqual({r["person"].username for r in page.context["rows"]}, {"s1", "s2"})
        self.assertEqual([f["person"].username for f in page.context["found"]], ["t1"])      # hali yozmagan odamga ham yozsa bo'ladi
        self.assertEqual(self.names("?q=S2 test"), ["s2"])

    def test_unknown_person_and_admin_are_not_opened(self):
        for pk in (self.admin2.pk, 99999):
            self.assertEqual(self.desk(f"?suhbat={pk}").status_code, 404)

    def test_text_is_escaped(self):
        self.write(self.s1, "<script>alert(1)</script>")
        self.assertNotContains(self.desk(), "<script>alert(1)")

    def test_queries_do_not_grow_with_rows(self):
        self.write(self.s1)
        self.desk()
        with self.assertNumQueries(FuzzyInt(1, 40)) as few:
            self.desk()
        for i in range(6):
            person = mk_user(f"n{i}")
            enroll(self.course, person)
            self.write(person)
        with self.assertNumQueries(len(few)):
            self.desk()

    def test_russian(self):
        self.write(self.s1)
        User.objects.filter(pk=self.admin.pk).update(language="ru")
        self.admin.refresh_from_db()
        self.assertContains(self.desk(f"?suhbat={self.s1.pk}"), "Закрыть беседу")


class FuzzyInt(int):
    def __new__(cls, low, high):
        obj = super().__new__(cls, high)
        obj.low, obj.high = low, high
        return obj

    def __eq__(self, other):
        return self.low <= other <= self.high

    __hash__ = int.__hash__


class CloseTests(SupportBase):
    def act(self, user, name, **data):
        self.login(self.admin)
        return self.client.post(reverse("community:support_action", args=[user.pk, name]), data)

    def test_admin_closes_and_new_message_reopens(self):
        self.write(self.s1)
        self.assertRedirects(self.act(self.s1, "yopish"), PAGE)
        self.assertEqual((self.names(), self.names("?holat=yopilgan"), support.unread_count(self.admin)), ([], ["s1"], 0))
        self.login(self.s1)
        self.assertContains(self.client.get(PAGE), "Bu suhbat yopilgan")
        self.write(self.s1, "Yana savol")
        self.assertEqual((self.names(), self.names("?holat=yopilgan")), (["s1"], []))

    def test_idle_chat_closes_itself_but_unanswered_never(self):
        self.set(support_idle_hours=24)
        self.write(self.s1)
        self.write(self.s2)
        self.write(self.s2, "Javob", sender=self.admin)
        self.idle(self.s1, 30)
        self.idle(self.s2, 30)
        self.assertEqual((self.names(), self.names("?holat=yopilgan")), (["s1"], ["s2"]))
        self.idle(self.s2, 20)
        self.assertEqual(self.names("?holat=yopilgan"), [])

    def test_block_and_unblock(self):
        self.write(self.s1)
        self.act(self.s1, "bloklash", muddat="24", sabab="Haqorat")
        with self.assertRaisesMessage(PermissionDenied, "Sababi: Haqorat"):
            self.write(self.s1)
        self.login(self.s1)
        self.assertContains(self.client.get(PAGE), "Haqorat")
        resp = self.client.post(reverse("community:chat_send", args=[support.room_for(self.s1).pk]), {"body": "?"})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("Haqorat", resp.json()["error"])
        self.write(self.s2)                                                  # boshqalarga ta'sir qilmaydi
        self.write(self.s1, "Ogohlantirish", sender=self.admin)              # admin yoza oladi
        self.assertEqual(self.names("?holat=bloklangan"), ["s1"])
        self.act(self.s1, "ochish")
        self.write(self.s1, "Rahmat")

    def test_block_ends_by_itself(self):
        support.block(support.room_for(self.s1), self.admin, hours=1)
        self.assertTrue(support.denial(self.s1))
        SupportChat.objects.update(blocked_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(support.denial(self.s1), "")
        support.block(support.room_for(self.s1), self.admin)                 # muddatsiz
        self.assertTrue(support.denial(self.s1))


class SwitchTests(SupportBase):
    def save(self, **data):
        self.login(self.admin)
        self.client.post(reverse("community:support_settings"), data)
        return PlatformSettings.get()

    def test_switched_off_for_all_but_admins(self):
        self.save()
        self.assertFalse(support.is_open())
        with self.assertRaises(PermissionDenied):
            self.write(self.s1)
        self.write(self.s1, "Admin yozdi", sender=self.admin)
        self.login(self.s1)
        page = self.client.get(PAGE)
        self.assertContains(page, "Çat hozir yopiq")
        self.assertContains(page, "is-denied")
        chat.send_message(chat.course_room(self.course, self.s1), self.s1, "Kurs chati ishlaydi")
        self.save(yoqilgan="1")
        self.write(self.s1)

    def test_switches_itself_off_at_the_chosen_time(self):
        s = self.save(yoqilgan="1", ochadi="3", jim="72")
        self.assertAlmostEqual(s.support_off_at, timezone.now() + timedelta(hours=3), delta=timedelta(minutes=1))
        self.assertEqual((s.support_idle_hours, support.is_open()), (72, True))
        self.assertEqual(self.save(yoqilgan="1", ochadi="avvalgi").support_off_at, s.support_off_at)
        self.set(support_off_at=timezone.now() - timedelta(minutes=1))
        self.assertTrue(support.denial(self.s1))
        self.assertIsNone(self.save(yoqilgan="1").support_off_at)            # qayta yoqildi
        self.assertEqual(support.denial(self.s1), "")

    def test_site_wide_chat_switch_also_stops_it(self):
        self.set(chat_enabled=False)
        self.assertTrue(support.denial(self.s1))
        self.assertContains(self.desk(), "Saytdagi hamma çat öçirilgan")


class PresenceTests(SupportBase):
    def test_visit_marks_last_seen(self):
        self.assertFalse(self.s1.is_online)
        self.login(self.s1)
        self.client.get(PAGE)
        self.s1.refresh_from_db()
        self.assertTrue(self.s1.is_online)
        old = timezone.now() - timedelta(minutes=5)
        User.objects.filter(pk=self.s1.pk).update(last_seen=old)
        self.assertFalse(User.objects.get(pk=self.s1.pk).is_online)


class MigrationTests(SupportBase):
    """Eski shaxsiy chatlar: administrator bilan yozilgani ko'chadi, o'qituvchiniki joyida qoladi."""

    def setUp(self):
        super().setUp()
        self.module = importlib.import_module("community.migrations.0007_move_admin_chats")

    def test_admin_chats_move_and_unread_stays_unread(self):
        first, second = chat.direct_room(self.s1, self.admin), chat.direct_room(self.s1, self.admin2)
        other = chat.direct_room(self.s1, self.teacher)
        chat.send_message(first, self.s1, "A")
        chat.send_message(first, self.admin, "B")
        chat.send_message(second, self.s1, "C")
        chat.send_message(other, self.teacher, "D")
        chat.direct_room(self.s2, self.admin)                                # bo'sh xona
        self.module.move(apps, None)
        room = ChatRoom.objects.get(kind="support")
        self.assertEqual((room.student, [m.body for m in room.messages.all()]), (self.s1, ["A", "B", "C"]))
        self.assertEqual(list(ChatRoom.objects.filter(kind="direct")), [other])
        self.assertTrue(room.support.waiting)
        self.assertEqual((support.unread_count(self.admin), support.unread_count(self.s1)), (1, 1))

    def test_unread_course_replies_get_a_bell(self):
        room = chat.course_room(self.course, self.s1)
        chat.send_message(room, self.teacher, "Birinchi")
        chat.send_message(room, self.teacher, "Ikkinchi")
        Notification.objects.all().delete()
        self.module.notify_unread(apps, None)
        self.assertEqual([(n.user, n.text, n.url) for n in Notification.objects.all()], [(self.s1, "💬 T1 Test: Ikkinchi", chat.room_url(room))])
        ChatReadState.objects.update_or_create(room=room, user=self.s1, defaults={"last_message_id": ChatMessage.objects.last().pk})
        Notification.objects.all().delete()
        self.module.notify_unread(apps, None)
        self.assertFalse(Notification.objects.exists())


class SupportSocketTests(TransactionTestCase):
    def setUp(self):
        self.admin, self.admin2, self.s1 = mk_user("boss", "admin"), mk_user("boss2", "admin"), mk_user("s1")
        self.room = support.room_for(self.s1)

    async def join(self, path, user):
        c = WebsocketCommunicator(URLRouter(websocket_urlpatterns), path)
        c.scope["user"] = user
        self.assertTrue((await c.connect())[0])
        return c

    async def test_both_sides_in_real_time(self):
        student, desk = await self.join(f"/ws/chat/{self.room.pk}/", self.s1), await self.join("/ws/me/", self.admin)
        colleague, me = await self.join("/ws/me/", self.admin2), await self.join("/ws/me/", self.s1)
        await student.send_json_to({"body": "Yordam kerak"})
        self.assertEqual((await student.receive_json_from(timeout=3))["body"], "Yordam kerak")
        for admin in (desk, colleague):
            push = await admin.receive_json_from(timeout=3)
            self.assertEqual((push["support"], push["unread"], push["url"]), (True, 1, f"{PAGE}?suhbat={self.s1.pk}"))
        await database_sync_to_async(chat.send_message)(self.room, self.admin, "Eshitaman")
        self.assertEqual((await student.receive_json_from(timeout=3))["body"], "Eshitaman")
        self.assertEqual((await me.receive_json_from(timeout=3))["url"], PAGE)
        self.assertEqual((await colleague.receive_json_from(timeout=3))["kind"], "support")   # hamkasbida faqat ro'yxat yangilanadi
        for c in (student, desk, colleague, me):
            await c.disconnect()

    async def test_block_stops_an_open_chat(self):
        student, me = await self.join(f"/ws/chat/{self.room.pk}/", self.s1), await self.join("/ws/me/", self.s1)
        await database_sync_to_async(support.block)(self.room, self.admin, 0, "Spam")
        self.assertEqual((await me.receive_json_from(timeout=3))["kind"], "support")
        await student.send_json_to({"body": "hali ham yozaman"})
        got = await student.receive_json_from(timeout=3)
        self.assertEqual(got["type"], "error")
        self.assertIn("Spam", got["error"])
        self.assertEqual(await database_sync_to_async(ChatMessage.objects.count)(), 0)
        await student.disconnect()
        await me.disconnect()

    async def test_visible_page_keeps_user_active(self):
        me = await self.join("/ws/me/", self.s1)
        await me.send_json_to({"action": "seen"})
        self.assertTrue(await me.receive_nothing(timeout=0.5))
        self.assertTrue((await database_sync_to_async(User.objects.get)(pk=self.s1.pk)).is_online)
        await me.disconnect()
