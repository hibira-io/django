from django.contrib import admin
from django.urls import include, path

from tests.liveapp import views

urlpatterns = [
    path("hibira/", include("django_hibira.urls")),
    path("admin/", admin.site.urls),
    path("api/chat/", include("django_hibira.chat.urls")),
    path("rooms/<int:pk>/", views.room, name="room"),
]
