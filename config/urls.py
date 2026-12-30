from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from accounts import views as accounts_views
from courses import catalog

admin.site.site_header = "di-talim.uz — boshqaruv"
admin.site.site_title = "di-talim.uz"
admin.site.index_title = "Kengaytirilgan boshqaruv"

urlpatterns = [
    path("admin/login/", RedirectView.as_view(pattern_name="accounts:login", query_string=True)),      # bitta kirish oynasi, bitta himoya
    path("admin/", admin.site.urls),
    path("", accounts_views.home, name="home"),
    path("robots.txt", catalog.robots, name="robots"),
    path("sitemap.xml", catalog.site_map, name="sitemap"),
    path("", include("accounts.urls")),
    path("kurslar/", include("courses.urls")),
    path("", include("assessments.urls")),
    path("", include("gamification.urls")),
    path("", include("community.urls")),
    path("", include("analytics.urls")),
    path("", include("design.urls")),
    path("", include("ops.urls")),
    path("", include("telegram.urls")),
    path("", include("study.urls")),
    path("", include("privacy.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
