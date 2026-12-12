"""Customer-managed chat (django_hibira.chat). The HTTP contract itself is
also checked by the cross-framework conformance suite in CI."""

import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import hibira
import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import transaction
from django.test import Client, override_settings
from django.utils import timezone

from django_hibira.chat import outbox
from django_hibira.chat.models import Conversation, Member, Message, Outbox
from django_hibira.chat.service import Chat

pytestmark = pytest.mark.django_db

BASE = {
    "APP_ID": "app_1",
    "KEY": "key_1",
    "SECRET": "secret_1",
    "HOST": "hibira.test",
}
CHAT = {
    "AUTHENTICATORS": ["tests.chatapp.auth.bearer", "django_hibira.chat.auth.session"],
    "TENANT": "tests.chatapp.auth.tenant",
    "PUBLISH": "worker",
}


def chat_settings(**extra):
    return override_settings(HIBIRA={**BASE, "CHAT": {**CHAT, **extra}})


@pytest.fixture(autouse=True)
def chat_config(settings):
    settings.HIBIRA = {**BASE, "CHAT": dict(CHAT)}


@pytest.fixture
def users(db):
    out = {}
    for username, first in [("alice", "Alice"), ("bob", "Bob"), ("carol", "Carol"), ("tina", "Tina")]:
        out[username] = User.objects.create_user(username, password="pw", first_name=first)
    return out


class Api:
    def __init__(self, username):
        self.client = Client()
        self.headers = {"HTTP_AUTHORIZATION": f"Bearer test-{username}"}

    def __call__(self, method, path, body=None, **query):
        url = "/api/chat" + path
        if query:
            from urllib.parse import urlencode

            url += "?" + urlencode(query)
        fn = getattr(self.client, method.lower())
        if body is None:
            res = fn(url, **self.headers)
        else:
            res = fn(url, data=json.dumps(body), content_type="application/json", **self.headers)
        data = None
        if res.status_code != 204 and res.get("Content-Type", "").startswith("application/json"):
            data = res.json()
        return res.status_code, data


@pytest.fixture
def api(users):
    return {name: Api(name) for name in users}


@pytest.fixture
def direct(api, users):
    status, data = api["alice"]("POST", "/conversations", {"type": "direct", "members": [str(users["bob"].pk)]})
    assert status == 201
    return data["conversation"]


class FakeHibira:
    def __init__(self):
        self.sent = []
        self.terminated = []
        self.fail = None

    def trigger(self, channel, event, data, socket_id=None):
        if self.fail:
            raise self.fail
        self.sent.append((channel, event, data))

    def trigger_batch(self, events):
        if self.fail:
            raise self.fail
        self.sent.extend((e["channel"], e["name"], e["data"]) for e in events)

    def terminate_user_connections(self, user_id):
        if self.fail:
            raise self.fail
        self.terminated.append(user_id)


def test_me_and_401(api, users):
    assert Client().get("/api/chat/me").status_code == 401
    assert Client().get("/api/chat/me").json()["error"]["code"] == "unauthenticated"
    status, data = api["alice"]("GET", "/me")
    assert status == 200
    assert data == {
        "user": {"id": str(users["alice"].pk), "name": "Alice", "avatar_url": None},
        "user_channel": f"private-chat-user.{users['alice'].pk}",
    }


def test_send_writes_message_and_hint_in_one_transaction(api, direct, users):
    status, data = api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": "secret text", "client_id": "c1"})
    assert status == 201
    msg = data["message"]
    assert (msg["seq"], msg["text"], msg["sender"], msg["name"]) == (1, "secret text", str(users["alice"].pk), "Alice")
    rows = Outbox.objects.filter(event="message")
    assert [(r.channel, r.payload) for r in rows] == [
        (f"private-chat.{direct['id']}", {"seq": 1, "from": str(users["alice"].pk), "rev": msg["rev"]})
    ]
    # Hints never carry message text.
    assert all("secret" not in json.dumps(r.payload) for r in Outbox.objects.all())


def test_rolled_back_send_leaves_no_message_and_no_hint(api, direct):
    before = Outbox.objects.count()
    status, data = api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": "x", "attachments": ["01NOPE"]})
    assert status == 422
    assert data["error"]["code"] == "invalid"
    assert Message.objects.count() == 0
    assert Outbox.objects.count() == before
    assert Conversation.objects.get(pk=direct["id"]).last_seq == 0


def test_outsider_gets_404_and_channel_auth_is_members_only(api, direct, users):
    cid = direct["id"]
    assert api["carol"]("GET", f"/conversations/{cid}")[0] == 404
    assert api["carol"]("GET", f"/conversations/{cid}/messages")[0] == 404
    assert api["carol"]("GET", "/attachments/whatever")[0] == 404

    def auth(who, channel):
        return api[who].client.post(
            "/api/chat/auth", {"socket_id": "1.2", "channel_name": channel}, **api[who].headers
        ).status_code

    assert auth("alice", f"private-chat.{cid}") == 200
    assert auth("bob", f"presence-chat.{cid}") == 200
    assert auth("carol", f"private-chat.{cid}") == 403
    assert auth("alice", f"private-chat-user.{users['alice'].pk}") == 200
    assert auth("alice", f"private-chat-user.{users['bob'].pk}") == 403


def test_session_channel_auth_through_hibira_auth(users, direct):
    browser = Client()
    browser.force_login(users["bob"])
    res = browser.post("/hibira/auth", {"socket_id": "1.2", "channel_name": f"private-chat.{direct['id']}"})
    assert res.status_code == 200
    assert res.json()["auth"].startswith("key_1:")
    browser.force_login(users["carol"])
    assert browser.post("/hibira/auth", {"socket_id": "1.2", "channel_name": f"private-chat.{direct['id']}"}).status_code == 403


def test_session_writes_need_csrf(users, direct):
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(users["alice"])
    url = f"/api/chat/conversations/{direct['id']}/messages"
    assert browser.get(url).status_code == 200
    res = browser.post(url, data=json.dumps({"text": "hi"}), content_type="application/json")
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "forbidden"
    browser.get("/api/chat/me")
    token = browser.cookies.get("csrftoken")
    if token is None:  # the chat routes don't set the cookie; your pages do
        from django.middleware.csrf import _get_new_csrf_string

        token = _get_new_csrf_string()
        browser.cookies["csrftoken"] = token
    res = browser.post(url, data=json.dumps({"text": "hi"}), content_type="application/json", HTTP_X_CSRFTOKEN=token.value if hasattr(token, "value") else token)
    assert res.status_code == 201


def test_tenants_are_isolated(api, direct):
    assert api["tina"]("GET", f"/conversations/{direct['id']}")[0] == 404
    status, data = api["tina"]("GET", "/conversations")
    assert data["conversations"] == []


def test_policy_hook_can_refuse(api, direct):
    with chat_settings(POLICY=lambda request, action, conv, msg: action != "send"):
        status, data = api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": "no"})
    assert status == 403


def test_unknown_member_ids_are_refused(api):
    status, data = api["alice"]("POST", "/conversations", {"type": "group", "members": ["999999"]})
    assert status == 422
    assert "999999" in data["error"]["message"]


def test_rate_limit(api, direct):
    with chat_settings(SENDS_PER_MINUTE=2):
        from django.core.cache import cache

        cache.clear()
        for i in range(2):
            assert api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": f"m{i}"})[0] == 201
        res = api["alice"].client.post(
            f"/api/chat/conversations/{direct['id']}/messages", data=json.dumps({"text": "x"}),
            content_type="application/json", **api["alice"].headers,
        )
    assert res.status_code == 429
    assert int(res["Retry-After"]) > 0


def test_removing_a_member_hints_and_can_terminate(api, users):
    alice, bob = str(users["alice"].pk), str(users["bob"].pk)
    _, data = api["alice"]("POST", "/conversations", {"type": "group", "title": "G", "members": [bob]})
    cid = data["conversation"]["id"]
    with chat_settings(TERMINATE_REMOVED=True):
        assert api["alice"]("DELETE", f"/conversations/{cid}/members/{bob}")[0] == 204
    events = {(r.channel, r.event) for r in Outbox.objects.all()}
    assert (f"private-chat.{cid}", "member.removed") in events
    assert (f"private-chat-user.{bob}", "conversation.removed") in events
    assert (f"user:{bob}", outbox.TERMINATE) in events
    assert api["bob"]("GET", f"/conversations/{cid}")[0] == 404
    # The owner leaving hands the group to the next member.
    _, data = api["alice"]("POST", "/conversations", {"type": "group", "members": [bob]})
    cid2 = data["conversation"]["id"]
    assert api["alice"]("DELETE", f"/conversations/{cid2}/members/{alice}")[0] == 204
    assert Member.objects.get(conversation_id=cid2, user_id=bob).role == "owner"


def test_attachments_use_app_storage_and_are_members_only(api, direct, tmp_path, settings):
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": str(tmp_path)}},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    cid = direct["id"]
    alice = api["alice"]
    res = alice.client.post(
        f"/api/chat/conversations/{cid}/attachments", {"file": SimpleUploadedFile("note.txt", b"hello")}, **alice.headers
    )
    assert res.status_code == 201
    att = res.json()["attachment"]
    assert (att["name"], att["mime"], att["size"]) == ("note.txt", "text/plain", 5)
    # Not visible to the other member until it is sent.
    assert api["bob"]("GET", f"/attachments/{att['id']}")[0] == 404
    status, data = alice("POST", f"/conversations/{cid}/messages", {"text": "", "attachments": [att["id"]]})
    assert status == 201
    assert data["message"]["attachments"][0]["id"] == att["id"]
    res = api["bob"].client.get(att["url"], **api["bob"].headers)
    assert res.status_code == 200
    assert b"".join(res.streaming_content) == b"hello"
    assert api["carol"]("GET", f"/attachments/{att['id']}")[0] == 404
    with chat_settings(MAX_UPLOAD_BYTES=3):
        res = alice.client.post(
            f"/api/chat/conversations/{cid}/attachments", {"file": SimpleUploadedFile("big.txt", b"hello")}, **alice.headers
        )
    assert res.status_code == 413


def test_worker_publishes_with_backoff_and_dead_letter(api, direct):
    api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": "hi"})
    fake = FakeHibira()
    fake.fail = hibira.HTTPError(503, "unavailable")
    with chat_settings(OUTBOX_MAX_ATTEMPTS=2):
        ok, failed = outbox.publish(client=fake)
        assert ok == 0 and failed > 0
        row = Outbox.objects.filter(event="message").get()
        assert row.attempts == 1 and row.available_at > timezone.now() and row.last_error == "HTTPError (HTTP 503)"
        # Not due yet.
        assert outbox.publish(client=fake) == (0, 0)
        Outbox.objects.update(available_at=timezone.now())
        outbox.publish(client=fake)
        row.refresh_from_db()
        assert row.dead_at is not None and row.attempts == 2
        assert outbox.status()["dead"] >= 1
        assert outbox.retry_dead() >= 1
        fake.fail = None
        ok, failed = outbox.publish(client=fake)
    assert failed == 0 and ok >= 1
    assert (f"private-chat.{direct['id']}", "message") in [(c, e) for c, e, _ in fake.sent]
    assert outbox.status()["pending"] == 0


def test_leases_stop_two_workers_publishing_the_same_row(api, direct):
    api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": "hi"})
    first = outbox.claim()
    second = outbox.claim()
    assert first and second == []
    # A crashed worker's lease runs out and another worker takes the row.
    Outbox.objects.update(claimed_until=timezone.now() - timedelta(seconds=1))
    assert {r.pk for r in outbox.claim()} == {r.pk for r in first}


def test_on_commit_publish(api, direct, monkeypatch, django_capture_on_commit_callbacks):
    fake = FakeHibira()
    monkeypatch.setattr("django_hibira.client.get_client", lambda: fake)
    with chat_settings(PUBLISH="on_commit"):
        with django_capture_on_commit_callbacks(execute=True):
            api["alice"]("POST", f"/conversations/{direct['id']}/messages", {"text": "hello"})
    assert (f"private-chat.{direct['id']}", "message") in [(c, e) for c, e, _ in fake.sent]
    assert Outbox.objects.filter(event="message", published_at__isnull=False).exists()


def test_outbox_command_status(api, direct, capsys):
    call_command("hibira_chat_outbox", "--status")
    assert json.loads(capsys.readouterr().out)["pending"] >= 1


def test_system_messages_do_not_count_as_unread(api, direct, users):
    Chat.for_user(users["alice"].pk).system_message(direct["id"], "Alice started the chat")
    status, data = api["bob"]("GET", "/conversations")
    conv = data["conversations"][0]
    assert conv["unread"] == 0 and conv["last_seq"] == 1
    _, data = api["bob"]("GET", f"/conversations/{direct['id']}/messages")
    assert data["messages"][0]["kind"] == "system" and data["messages"][0]["sender"] is None


@pytest.mark.django_db(transaction=True)
def test_worker_publishes_to_a_real_http_endpoint():
    """End to end over HTTP with the real hibira client (signed REST call)."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, json.loads(body)))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = {**BASE, "HOST": "127.0.0.1", "PORT": server.server_port, "USE_TLS": False, "ENABLED": False, "CHAT": CHAT}
        with override_settings(HIBIRA=cfg):
            users = {n: User.objects.create_user(n) for n in ("alice", "bob")}
            chat = Chat.for_user(users["alice"].pk)
            conv, _ = chat.create_conversation({"type": "direct", "members": [str(users["bob"].pk)]})
            chat.send(conv.pk, {"text": "do not leak me"})
            client = hibira.Client("app_1", "key_1", "secret_1", host="127.0.0.1", port=server.server_port, use_tls=False)
            ok, failed = outbox.publish(client=_RealTrigger(client))
    finally:
        server.shutdown()
    assert failed == 0 and ok >= 3
    paths = {p.split("?")[0] for p, _ in received}
    assert paths <= {"/apps/app_1/events", "/apps/app_1/batch_events"}
    assert "do not leak me" not in json.dumps(received)
    assert "auth_signature=" in received[0][0]


class _RealTrigger:
    """Sends through hibira.Client's request builder and transport, which the
    suite's autouse guard leaves alone (it only replaces Client.trigger)."""

    def __init__(self, client):
        self.client = client

    def trigger(self, channel, event, data, socket_id=None):
        return self.client._send(self.client._trigger_req(channel, event, data, socket_id))

    def trigger_batch(self, events):
        return self.client.trigger_batch(events)

    def terminate_user_connections(self, user_id):
        return self.client.terminate_user_connections(user_id)
