"""di-talim.uz LMS — sozlamalar."""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env(BASE_DIR / ".env")


def env(name, default=""):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return env(name, str(default)).lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [x.strip() for x in env(name, default).split(",") if x.strip()]


SECRET_KEY = env("SECRET_KEY", "dev-insecure-key-change-me")
DEBUG = env_bool("DEBUG", True)
if not DEBUG and SECRET_KEY == "dev-insecure-key-change-me":
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("DEBUG=False bo'lganda .env faylida SECRET_KEY berilishi shart.")
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "daphne",                      # ASGI server (runserver ham WebSocket'ni qo'llab-quvvatlaydi)
    "unfold",                      # zamonaviy admin dizayni (django-unfold)
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "accounts",
    "courses",
    "assessments",
    "gamification",
    "community",
    "analytics",
    "design",
    "ops",
    "telegram",
    "study",
    "privacy",
    "channels",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",   # DEBUG=False da static fayllarni (Tailwind, Unfold) o'zi beradi
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "design.language.language_middleware",
    "design.texts.site_text_middleware",
    "accounts.middleware.ApprovalMiddleware",
    "courses.publishing.due_middleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "courses.preview.PreviewMiddleware",            # «Talaba sifatida ko'rish»: view'ga eng yaqin turishi kerak
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "community.context_processors.counters",
                "design.context_processors.site",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# --- Real-time chat (Django Channels) ---
# REDIS_URL berilsa (production) — Redis; aks holda bitta jarayon uchun xotiradagi qatlam (development).
if env("REDIS_URL"):
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": [env("REDIS_URL")]}}}
else:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

if env("DB_NAME"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME"),
            "USER": env("DB_USER"),
            "PASSWORD": env("DB_PASSWORD"),
            "HOST": env("DB_HOST", "localhost"),
            "PORT": env("DB_PORT", "5432"),
        }
    }
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "home"

LANGUAGE_CODE = "uz"
LANGUAGES = [("uz", "O'zbekcha"), ("ru", "Русский")]
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "ops.files.MediaStorage"},                              # talaba ishlari va dars fayllari alohida, yopiq papkada
    "staticfiles": {"BACKEND": "config.storage.VersionedStaticFilesStorage"},     # manzilga ?v=<mazmun xeshi> qo'shadi
}
WHITENOISE_USE_FINDERS = True      # collectstatic unutilsa ham WhiteNoise loyihadagi yangi faylni beradi (restartdan keyin)
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
# Faqat ruxsati bor odamga beriladigan fayllar (ops/files.py). Bo'sh bo'lsa: media/ yonidagi private_media/
PRIVATE_MEDIA_ROOT = env("PRIVATE_MEDIA_ROOT")
# Ixtiyoriy: nginx'dagi "internal" manzil, masalan /himoyalangan/. Berilsa, katta fayllarni Python emas, nginx uzatadi
PRIVATE_MEDIA_ACCEL = env("PRIVATE_MEDIA_ACCEL")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Email (parolni tiklash havolasi) ---
# EMAIL_HOST berilmasa xatlar yuborilmaydi, server konsoliga chiqadi (development).
EMAIL_HOST = env("EMAIL_HOST")
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST else "django.core.mail.backends.console.EmailBackend"
EMAIL_READY = bool(EMAIL_HOST)         # False: emailni tasdiqlash so'ralmaydi, parolni tiklash sahifasi administratorga yo'naltiradi
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", EMAIL_PORT == 465)
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", not EMAIL_USE_SSL)
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "noreply@di-talim.uz")

# --- Zaxira nusxa (manage.py backup) ---
BACKUP_DIR = env("BACKUP_DIR", "/var/backups/ditalim")
BACKUP_DAYS = int(env("BACKUP_DAYS", "7"))              # oxirgi necha kunning nusxasi saqlanadi
BACKUP_WEEKS = int(env("BACKUP_WEEKS", "4"))            # undan eskisidan haftasiga bittadan

# --- Xatolar jurnali: konsol (journalctl) va «Boshqaruv → Server holati» sahifasi (ops/errors.py) ---
ERROR_REPORTS = "test" not in sys.argv[1:2]
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"not_probe": {"()": "django.utils.log.CallbackFilter", "callback": "ext://ops.errors.not_probe"}},
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        "site_errors": {"class": "ops.errors.SiteErrorHandler", "level": "ERROR", "filters": ["not_probe"]},
    },
    "root": {"handlers": ["console", "site_errors"], "level": "WARNING"},
    "loggers": {"django": {"handlers": [], "level": "INFO", "propagate": True},
                "django.request": {"level": "ERROR"}},             # 403 va 404 lar jurnalni to'ldirmasin
}

# --- Telegram xabarlari (telegram/service.py) ---
# Token berilmaguncha bot, muddat eslatmalari va haftalik xulosa o'chiq. Xabarlarni alohida xizmat yuboradi: manage.py run_telegram
TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN")
TELEGRAM_API_URL = env("TELEGRAM_API_URL", "https://api.telegram.org").rstrip("/")
# Telegram xabaridagi tugma ochadigan sayt manzili
SITE_URL = env("SITE_URL") or next((o for o in CSRF_TRUSTED_ORIGINS if "*" not in o), "")

# Topshiriq ZIP fayli chegarasi
MAX_ZIP_MB = int(env("MAX_ZIP_MB", "25"))
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 2000          # «Yozuvlar» sahifasida saytning hamma matni bitta formada yuboriladi (hozir 1000 taga yaqin)

# YouTube playeri sayt manzilini (referrer) talab qiladi: Django standarti "same-origin" bilan "Error 153" chiqadi
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "3600"))


# --- django-unfold (Django admin mavzusi) ---
from django.urls import reverse_lazy  # noqa: E402


def _nav(title, icon, name):
    return {"title": title, "icon": icon, "link": reverse_lazy(name)}


UNFOLD = {
    "SITE_TITLE": "design.panel.site_name",
    "SITE_HEADER": "design.panel.site_name",
    "SITE_SUBHEADER": "Kengaytirilgan boshqaruv",
    "SITE_URL": "/",
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": True,
    "BORDER_RADIUS": "10px",
    "COLORS": {"primary": "design.panel.site_colors"},      # «Rang va logotip» sahifasidagi asosiy rang
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": False,
        "navigation": [
            {"title": "Oddiy boshqaruv", "items": [
                _nav("Boshqaruvga qaytish", "arrow_back", "accounts:admin_panel"),
                {"title": "Saytni ko'rish", "icon": "home", "link": "/"},
                _nav("Statistika", "monitoring", "analytics:overview"),
                _nav("Rang va logotip", "palette", "accounts:design_center"),
                _nav("Chat javobgarlari", "alt_route", "accounts:chat_routing"),
            ]},
            {"title": "Foydalanuvchilar", "collapsible": True, "items": [
                _nav("Foydalanuvchilar", "group", "admin:accounts_user_changelist"),
                _nav("Platforma sozlamalari", "settings", "admin:accounts_platformsettings_changelist"),
            ]},
            {"title": "O'quv jarayoni", "collapsible": True, "items": [
                _nav("Kurslar", "menu_book", "admin:courses_course_changelist"),
                _nav("Modullar", "folder", "admin:courses_module_changelist"),
                _nav("Mavzular", "article", "admin:courses_topic_changelist"),
                _nav("Kompetensiyalar", "psychology", "admin:courses_competency_changelist"),
                _nav("Yozilishlar", "how_to_reg", "admin:courses_enrollment_changelist"),
                _nav("Sertifikatlar", "workspace_premium", "admin:courses_certificate_changelist"),
            ]},
            {"title": "Baholash", "collapsible": True, "items": [
                _nav("Testlar", "quiz", "admin:assessments_quiz_changelist"),
                _nav("Topshiriqlar", "assignment", "admin:assessments_assignment_changelist"),
                _nav("Ochiq savollar", "help", "admin:assessments_openquestion_changelist"),
                _nav("Yuborilgan ishlar", "upload_file", "admin:assessments_submission_changelist"),
                _nav("Test urinishlari", "fact_check", "admin:assessments_attempt_changelist"),
                _nav("Ochiq savol javoblari", "rate_review", "admin:assessments_openanswer_changelist"),
                _nav("Plagiat ogohlantirishlari", "content_copy", "admin:assessments_plagiarismflag_changelist"),
            ]},
            {"title": "Chat va forum", "collapsible": True, "items": [
                _nav("Chat xonalari", "forum", "admin:community_chatroom_changelist"),
                _nav("Forum mavzulari", "chat", "admin:community_thread_changelist"),
                _nav("Forum javoblari", "reply", "admin:community_post_changelist"),
                _nav("Bildirishnomalar", "notifications", "admin:community_notification_changelist"),
                _nav("Yutuqlar", "emoji_events", "admin:gamification_userbadge_changelist"),
            ]},
            {"title": "Dizayn (kodsiz)", "collapsible": True, "items": [
                _nav("Sayt dizayni (rang, logo)", "palette", "admin:design_sitetheme_changelist"),
                _nav("Menyu bandlari", "menu", "admin:design_navitem_changelist"),
                _nav("Sahifa bloklari", "view_quilt", "admin:design_siteblock_changelist"),
                _nav("Formalar", "dynamic_form", "admin:design_formdefinition_changelist"),
                _nav("Forma javoblari", "inbox", "admin:design_formsubmission_changelist"),
            ]},
        ],
    },
}
