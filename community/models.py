import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from courses.live import kept


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    text = models.TextField()
    url = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class ChatRoom(models.Model):
    """Chat xonasi: ikki kishi o'rtasida (direct), butun kurs (course) / bitta topshiriq (item) doirasida talaba ↔ javobgarlar
    yoki foydalanuvchi ↔ sayt administratorlari (support, holati SupportChat da)."""

    class Kind(models.TextChoices):
        DIRECT = "direct", "Shaxsiy"          # yangisi ochilmaydi: eskilari bazada turadi, saytda ko'rinmaydi (chat.can_access_room)
        COURSE = "course", "Kurs bo'yicha"    # bu ham yopilgan: savol topshiriq chatida yoki «Biz bilan aloqa»da yoziladi
        ITEM = "item", "Topshiriq bo'yicha"
        SUPPORT = "support", "Biz bilan aloqa"

    CLOSED = (Kind.DIRECT, Kind.COURSE)

    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.DIRECT)
    user_a = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    user_b = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    course = models.ForeignKey("courses.Course", null=True, blank=True, on_delete=models.CASCADE, related_name="chat_rooms")
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.CASCADE, related_name="chat_rooms")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="course_chat_rooms")
    # kind=item: quyidagilardan aynan bittasi to'ldiriladi (course va topic ham saqlanadi)
    quiz = models.ForeignKey("assessments.Quiz", null=True, blank=True, on_delete=models.CASCADE, related_name="chat_rooms")
    assignment = models.ForeignKey("assessments.Assignment", null=True, blank=True, on_delete=models.CASCADE, related_name="chat_rooms")
    open_question = models.ForeignKey("assessments.OpenQuestion", null=True, blank=True, on_delete=models.CASCADE, related_name="chat_rooms")
    created_at = models.DateTimeField(auto_now_add=True)

    # Savatdagi test va topshiriqning chati ham ko'rinmaydi (courses/trash.py)
    objects = kept("quiz__trash", "assignment__trash", "open_question__trash")
    everything = models.Manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user_a", "user_b"], condition=models.Q(kind="direct"), name="unique_direct_room"),
            models.UniqueConstraint(fields=["course", "student"], condition=models.Q(kind="course"), name="unique_course_room"),
            models.UniqueConstraint(fields=["quiz", "student"], condition=models.Q(kind="item"), name="unique_quiz_room"),
            models.UniqueConstraint(fields=["assignment", "student"], condition=models.Q(kind="item"), name="unique_assignment_room"),
            models.UniqueConstraint(fields=["open_question", "student"], condition=models.Q(kind="item"), name="unique_question_room"),
            models.UniqueConstraint(fields=["student"], condition=models.Q(kind="support"), name="unique_support_room"),
        ]

    @property
    def item(self):
        return self.quiz or self.assignment or self.open_question

    @property
    def item_key(self):
        """Dars sahifasidagi topshiriq kaliti: "quiz-3", "assignment-7", "question-2"; oddiy xonalarda bo'sh."""
        for kind, pk in (("quiz", self.quiz_id), ("assignment", self.assignment_id), ("question", self.open_question_id)):
            if pk:
                return f"{kind}-{pk}"
        return ""


class ChatMessage(models.Model):
    room = models.ForeignKey(ChatRoom, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_messages")
    body = models.TextField(blank=True)      # faqat fayl yuborilsa — bo'sh
    is_code = models.BooleanField(default=False)
    # Faqat yopilgan kurs chatida: xabar qaysi dars sahifasidan yozilgan
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Faqat eski xabarlarda: ish chatdan topshirilgan paytda shu xabar qaysi ishning qismi bo'lgan
    submission = models.ForeignKey("assessments.Submission", null=True, blank=True, on_delete=models.SET_NULL, related_name="chat_messages")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


def _attachment_path(instance, filename):
    # Asl nom va kengaytma manzilda bo'lmaydi: yuborilgan .html sayt sahifasi bo'lib ochilmasin
    return f"chat/{timezone.localdate():%Y/%m}/{uuid.uuid4().hex}"


class ChatAttachment(models.Model):
    """Xabarga biriktirilgan fayl. Faqat community:chat_file orqali, xonaga kira oladiganlarga beriladi."""

    IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}

    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=_attachment_path)
    name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("community:chat_file", args=[self.pk])

    @property
    def extension(self):
        return self.name.rsplit(".", 1)[-1].lower() if "." in self.name else ""

    @property
    def image_type(self):
        return self.IMAGE_TYPES.get(self.extension, "")


class ChatReadState(models.Model):
    """Foydalanuvchi xonada qaysi xabargacha o'qiganini eslab qoladi (o'qilmaganlar hisobi uchun)."""

    room = models.ForeignKey(ChatRoom, on_delete=models.CASCADE, related_name="read_states")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    last_message_id = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["room", "user"], name="one_read_state_per_user_room")]


class SupportChat(models.Model):
    """«Biz bilan aloqa» suhbatining holati (community/support.py). O'qilganlik adminlar uchun umumiy: biri o'qisa, hammasida o'qilgan."""

    room = models.OneToOneField(ChatRoom, on_delete=models.CASCADE, related_name="support")
    waiting = models.BooleanField(default=False)                                  # oxirgi so'z foydalanuvchida, javob kutyapti
    last_message_at = models.DateTimeField(null=True, blank=True)                 # bo'sh: hali hech kim yozmagan
    last_user_message_id = models.PositiveBigIntegerField(default=0)
    staff_read_id = models.PositiveBigIntegerField(default=0)                     # adminlar qaysi xabargacha o'qigan
    closed_at = models.DateTimeField(null=True, blank=True)
    blocked_at = models.DateTimeField(null=True, blank=True)
    blocked_until = models.DateTimeField(null=True, blank=True)                   # bo'sh: muddatsiz
    blocked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    block_reason = models.CharField(max_length=300, blank=True)

    @property
    def is_blocked(self):
        return self.blocked_at is not None and (self.blocked_until is None or self.blocked_until > timezone.now())


class Thread(models.Model):
    course = models.ForeignKey("courses.Course", null=True, blank=True, on_delete=models.CASCADE, related_name="threads")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="threads")
    title = models.CharField("Mavzu", max_length=200)
    body = models.TextField("Savol / xabar")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def get_absolute_url(self):
        return reverse("community:thread_detail", args=[self.pk])


class Post(models.Model):
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, related_name="posts")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="posts")
    body = models.TextField("Javob")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
