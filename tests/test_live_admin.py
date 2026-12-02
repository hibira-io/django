import json
import re
import time

import pytest
from django.contrib.auth.models import Permission, User
from django.core import signing
from django.db import transaction
from django.test import override_settings

from django_hibira.live_admin import changed, notify
from django_hibira.live_admin import channels as ch
from django_hibira.live_admin.middleware import SINCE_SALT
from django_hibira.testing import capture_broadcasts
from tests.adminapp.models import Article, Secret, Tag, Unregistered

HIBIRA = {"APP_ID": "app_1", "KEY": "key_1", "SECRET": "secret_1", "HOST": "hibira.test"}


def admin_settings(**admin):
    return override_settings(HIBIRA={**HIBIRA, "ADMIN": admin})


def config_of(response):
    html = response.content.decode()
    m = re.search(r'<script id="hibira-admin-config" type="application/json">(.*?)</script>', html, re.DOTALL)
    return json.loads(m.group(1)) if m else None


@pytest.fixture
def staff(db):
    return User.objects.create_superuser("mei", "mei@example.com", "pw", first_name="Mei", last_name="Lin")


@pytest.fixture
def staff_client(client, staff):
    client.force_login(staff)
    return client


@pytest.fixture
def authed(monkeypatch):
    """Records what channel auth signs instead of calling Hibira."""
    signed = []

    def authenticate_channel(self, channel, socket_id, user_data=None):
        signed.append({"channel": channel, "user_data": user_data})
        return {"auth": "key_1:sig"}

    monkeypatch.setattr("hibira.Client.authenticate_channel", authenticate_channel)
    return signed


# ---- Page injection ------------------------------------------------------


def test_admin_pages_get_the_live_admin(staff_client):
    response = staff_client.get("/admin/")
    html = response.content.decode()
    assert "django_hibira/admin/live-admin.js" in html
    assert "django_hibira/hibira.js" in html
    assert 'name="hibira-key" content="key_1"' in html
    config = config_of(response)
    assert config["online"] == ch.ONLINE
    assert config["me"]["name"] == "Mei Lin"
    assert config["me"]["initials"] == "ML"
    assert config["page"]["kind"] == "other"
    assert config["page"]["room"].startswith("presence-hibira-admin-page-")


def test_change_list_config(staff_client):
    config = config_of(staff_client.get("/admin/adminapp/article/"))
    assert config["page"]["kind"] == "list"
    assert config["page"]["list"] == "private-hibira-admin-list-adminapp.article"
    assert config["page"]["model"] == "adminapp.article"


def test_change_form_config(staff_client):
    article = Article.objects.create(title="Hello")
    config = config_of(staff_client.get(f"/admin/adminapp/article/{article.pk}/change/"))
    page = config["page"]
    assert page["kind"] == "change"
    assert page["pk"] == str(article.pk)
    assert page["record"] == ch.record_channel(Article, article.pk)
    assert page["lock"] is True
    assert page["list"] == ch.list_channel(Article)
    assert "room" not in page


def test_model_admin_can_opt_out(staff_client):
    secret = Secret.objects.create(value="x")
    config = config_of(staff_client.get(f"/admin/adminapp/secret/{secret.pk}/change/"))
    assert config["page"]["kind"] == "other"
    assert "record" not in config["page"]


def test_settings_turn_features_off(staff_client):
    article = Article.objects.create(title="Hello")
    with admin_settings(ONLINE=False, LOCKS=False, LIVE_RECORDS=False):
        config = config_of(staff_client.get(f"/admin/adminapp/article/{article.pk}/change/"))
    assert config["online"] is None
    assert config["page"]["lock"] is False
    assert "list" not in config["page"]


def test_not_for_anonymous_or_non_staff(client, db):
    assert "live-admin.js" not in client.get("/admin/login/").content.decode()
    user = User.objects.create_user("ken", password="pw")
    client.force_login(user)
    assert "live-admin.js" not in client.get("/admin/login/").content.decode()


def test_not_in_popups_or_own_refreshes(staff_client):
    assert "live-admin.js" not in staff_client.get("/admin/adminapp/article/?_popup=1").content.decode()
    response = staff_client.get("/admin/adminapp/article/", HTTP_X_HIBIRA_REFRESH="1")
    assert "live-admin.js" not in response.content.decode()


def test_not_outside_the_admin(staff_client, db):
    from tests.liveapp.models import Room

    room = Room.objects.create(name="a")
    assert "live-admin.js" not in staff_client.get(f"/rooms/{room.pk}/").content.decode()


@override_settings(HIBIRA={"APP_ID": "", "KEY": "", "SECRET": ""})
def test_not_without_credentials(staff_client, monkeypatch):
    for name in ("HIBIRA_APP_ID", "HIBIRA_APP_KEY", "HIBIRA_APP_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert "live-admin.js" not in staff_client.get("/admin/").content.decode()


def test_unknown_admin_setting(staff_client):
    from django.core.exceptions import ImproperlyConfigured

    with admin_settings(LOCK=True), pytest.raises(ImproperlyConfigured):
        staff_client.get("/admin/")


# ---- Channel auth ----------------------------------------------------------


def auth(client, channel, **extra):
    return client.post("/hibira/auth", {"channel_name": channel, "socket_id": "1.2", **extra})


def test_online_presence(staff_client, staff, authed):
    since = signing.TimestampSigner(salt=SINCE_SALT).sign("1700000000000")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(time, "time", lambda: 1700000000.5)
        assert auth(staff_client, ch.ONLINE, since=since).status_code == 200
    data = authed[0]["user_data"]
    assert data["user_id"] == str(staff.pk)
    assert data["user_info"]["name"] == "Mei Lin"
    assert data["user_info"]["since"] == 1700000000000


def test_forged_since_is_ignored(staff_client, authed):
    before = int(time.time() * 1000)
    assert auth(staff_client, ch.ONLINE, since="1").status_code == 200
    assert authed[0]["user_data"]["user_info"]["since"] >= before


def test_record_channel_needs_view_permission(client, db, authed):
    user = User.objects.create_user("ken", password="pw", is_staff=True)
    client.force_login(user)
    channel = ch.record_channel(Article, 1)
    assert auth(client, channel).status_code == 403

    user.user_permissions.add(Permission.objects.get(codename="view_article"))
    user = User.objects.get(pk=user.pk)
    client.force_login(user)
    assert auth(client, channel).status_code == 200
    assert authed[-1]["user_data"]["user_info"]["edit"] is False


def test_record_channel_editor(staff_client, authed):
    assert auth(staff_client, ch.record_channel(Article, 1)).status_code == 200
    assert authed[0]["user_data"]["user_info"]["edit"] is True


def test_list_channel(staff_client, authed):
    assert auth(staff_client, ch.list_channel(Article)).status_code == 200
    assert auth(staff_client, "private-hibira-admin-list-nope.nothing").status_code == 403


def test_user_channel_only_your_own(staff_client, staff, authed):
    assert auth(staff_client, ch.user_channel(staff)).status_code == 200
    assert auth(staff_client, ch.user_channel(staff.pk + 1)).status_code == 403


def test_non_staff_refused(client, db, authed):
    user = User.objects.create_user("ken", password="pw")
    client.force_login(user)
    for channel in (ch.ONLINE, ch.page_channel("/admin/"), ch.list_channel(Article), ch.user_channel(user)):
        assert auth(client, channel).status_code == 403
    assert authed == []


def test_unknown_admin_channel_refused(staff_client, authed):
    assert auth(staff_client, "presence-hibira-admin-whatever").status_code == 403
    assert auth(staff_client, "private-hibira-admin-whatever").status_code == 403


def test_custom_permission_and_user_info(client, db, authed):
    user = User.objects.create_user("ken", password="pw")
    client.force_login(user)
    with admin_settings(
        PERMISSION=lambda request: request.user.username == "ken",
        USER_INFO=lambda u: {"name": "Ken W.", "avatar": "https://example.com/ken.png"},
    ):
        assert auth(client, ch.ONLINE).status_code == 200
    info = authed[0]["user_data"]["user_info"]
    assert info["name"] == "Ken W."
    assert info["avatar"] == "https://example.com/ken.png"


def test_initials():
    assert ch._initials("Mei Lin") == "ML"
    assert ch._initials("ken") == "KE"
    assert ch._initials("陳小明") == "陳"
    assert ch._initials("") == "?"


# ---- Change events ---------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_saves_and_deletes_are_sent():
    with capture_broadcasts() as sent:
        article = Article.objects.create(title="a")
        article.title = "b"
        article.save()
        pk = article.pk
        article.delete()
    events = sent.events("changed")
    assert [e.data["changes"] for e in events] == [
        [{"pk": str(pk), "action": "created"}],
        [{"pk": str(pk), "action": "saved"}],
        [{"pk": str(pk), "action": "deleted"}],
    ]
    assert events[0].channels == "private-hibira-admin-list-adminapp.article"
    assert events[0].data["by"] is None


@pytest.mark.django_db(transaction=True)
def test_one_event_per_model_per_transaction():
    with capture_broadcasts() as sent, transaction.atomic():
        article = Article.objects.create(title="a")
        article.save()
        for i in range(3):
            Tag.objects.create(article=article, name=str(i))
        other = Article.objects.create(title="b")
    (event,) = sent.events("changed")
    assert event.data["changes"] == [
        {"pk": str(article.pk), "action": "created"},
        {"pk": str(other.pk), "action": "created"},
    ]


@pytest.mark.django_db(transaction=True)
def test_rolled_back_changes_are_not_sent():
    with capture_broadcasts() as sent:
        with pytest.raises(RuntimeError), transaction.atomic():
            Article.objects.create(title="a")
            raise RuntimeError
        with transaction.atomic():
            other = Article.objects.create(title="b")
    assert [e.data["changes"] for e in sent.events("changed")] == [[{"pk": str(other.pk), "action": "created"}]]


@pytest.mark.django_db(transaction=True)
def test_unregistered_excluded_and_opted_out_models_are_quiet():
    with capture_broadcasts() as sent:
        Unregistered.objects.create(value="x")
        Secret.objects.create(value="x")
        with admin_settings(EXCLUDE=["adminapp.article"]):
            Article.objects.create(title="a")
    assert sent.events("changed") == []


@pytest.mark.django_db(transaction=True)
def test_many_changes_become_a_refresh():
    with capture_broadcasts() as sent, transaction.atomic():
        for i in range(60):
            Article.objects.create(title=str(i))
    (event,) = sent.events("changed")
    assert event.data["refresh"] is True
    assert event.data["changes"] == []


@pytest.mark.django_db(transaction=True)
def test_changed_for_bulk_updates():
    with capture_broadcasts() as sent:
        a = Article.objects.create(title="a")
        sent.clear()
        Article.objects.update(title="z")
        changed(Article, [a.pk])
        changed(Article)
    events = sent.events("changed")
    assert events[0].data["changes"] == [{"pk": str(a.pk), "action": "saved"}]
    assert events[1].data["refresh"] is True


@pytest.mark.django_db(transaction=True)
def test_saving_in_the_admin_says_who(client):
    with capture_broadcasts() as sent:
        staff = User.objects.create_superuser("mei", "mei@example.com", "pw", first_name="Mei")
        client.force_login(staff)
        article = Article.objects.create(title="a")
        sent.clear()
        response = client.post(
            f"/admin/adminapp/article/{article.pk}/change/",
            {
                "title": "b",
                "tags-TOTAL_FORMS": "1",
                "tags-INITIAL_FORMS": "0",
                "tags-0-name": "news",
                "tags-0-article": str(article.pk),
            },
        )
    assert response.status_code == 302
    events = {e.data["model"]: e.data for e in sent.events("changed")}
    assert events["adminapp.article"]["changes"] == [{"pk": str(article.pk), "action": "saved"}]
    assert events["adminapp.article"]["by"]["name"] == "Mei"
    assert events["adminapp.article"]["by"]["id"] == str(staff.pk)
    assert set(events) == {"adminapp.article"}


# ---- Notifications --------------------------------------------------------


def test_notify(staff):
    with capture_broadcasts() as sent:
        notify(staff, "Order 12 is ready", title="Orders", level="success", url="/admin/", on_commit=False)
    (event,) = sent.events("notification")
    assert event.channels == [ch.user_channel(staff)]
    assert event.data == {"title": "Orders", "message": "Order 12 is ready", "level": "success", "url": "/admin/"}


def test_notify_many(staff, db):
    other = User.objects.create_user("ken", is_staff=True)
    with capture_broadcasts() as sent:
        notify(User.objects.filter(is_staff=True), "Deploy at 5", on_commit=False)
    (event,) = sent.events("notification")
    assert sorted(event.channels) == sorted([ch.user_channel(staff), ch.user_channel(other)])


def test_notify_level():
    with pytest.raises(ValueError):
        notify(1, "x", level="loud")
