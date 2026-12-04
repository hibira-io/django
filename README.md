# django-hibira

![django-hibira](.github/cover.jpg)

[![ci](https://github.com/hibira-io/django/actions/workflows/ci.yml/badge.svg)](https://github.com/hibira-io/django/actions/workflows/ci.yml)

Live Django pages over [Hibira](https://hibira.io), with no Django Channels,
ASGI server or Redis to run.

Hibira is a hosted realtime service that speaks the Pusher Channels protocol.
With this package your ordinary WSGI Django app renders HTML fragments as it
already does and broadcasts them: every open page appends, replaces or removes
them as they happen. It also signs your own private and presence channels,
verifies webhooks and serves push notification tokens.

- **Model broadcasts**: one decorator makes a list live on every page.
- **Live HTML**: send any template fragment to any page, from views, Celery
  tasks, management commands or the shell.
- **Waits for the commit**: nothing is sent for a rolled-back transaction.
- **Works with htmx** (new fragments are processed) and Turbo 8 (refreshes morph).
- **Live Django admin**: who's online, edit locks, change lists that refresh
  and toasts, for the stock admin and django-unfold.
- **No build step**: one script tag, pusher-js included.

Supports Django 4.2, 5.1, 5.2, 6.0 and 6.1 on Python 3.10+.

## Install

```sh
pip install django-hibira
```

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "django_hibira",
]

# urls.py
from django.urls import include, path

urlpatterns = [
    # ...
    path("hibira/", include("django_hibira.urls")),
]
```

Copy the app ID, key and secret from your app page on
[hibira.io/portal](https://hibira.io/portal) (the free plan needs no card)
into the environment:

```sh
HIBIRA_APP_ID=your-app-id
HIBIRA_APP_KEY=your-app-key
HIBIRA_APP_SECRET=your-app-secret
```

The secret is shown only once, when you create the app; the app ID and key
stay under Overview → Credentials. On the Free plan, allowed origins can't be
`*`: add every origin your pages load from (`http://localhost:8000` while
developing, plus your production domain), or browsers are refused.

Then check them:

```sh
python manage.py hibira_check
```

Add the scripts to your base template's `<head>`:

```django
{% load hibira %}
<head>
  ...
  {% hibira_scripts %}
</head>
```

## Make a list live

```python
# chat/models.py
from django.db import models
from django_hibira import broadcasts


@broadcasts(to="room", target="messages")
class Message(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="messages")
    body = models.TextField()
```

```django
{# chat/_message.html: the root element carries the message's dom_id #}
{% load hibira %}
<li id="{% dom_id message %}">{{ message.body }}</li>
```

```django
{# chat/room.html #}
{% load hibira %}
{% hibira_stream room %}
<ul id="messages">
  {% for message in room.messages.all %}{% include "chat/_message.html" %}{% endfor %}
</ul>
```

That's all. Creating a message renders `chat/_message.html` and appends it to
`#messages` on every page showing that room; saving it again replaces
`#message_<pk>`; deleting it removes the element. It works the same whether the
row was saved by a view, the admin, a Celery task or `manage.py shell`.

`broadcasts()` options:

| Option | Default | |
|---|---|---|
| `to` | the model class | The stream: an attribute path (`"room"`, `"room.workspace"`), a callable taking the instance, or None |
| `target` | plural model name (`messages`) | Element ID new rows go into |
| `insert` | `"append"` | Or `"prepend"` |
| `template` | `<app>/_<model>.html` | The row partial |
| `context_name` | model name (`message`) | The instance's name in the partial |
| `refresh` | `False` | Send a page refresh instead of fragments |
| `on` | create, update, delete | Which changes to broadcast |

`@broadcasts(to="project", refresh=True)` is the quickest way to make a page
live: each change tells the open pages to fetch themselves again (several
changes in a row become one fetch, the scroll position is kept, and a field
someone is typing in is never thrown away).

## Broadcast anything

```python
import django_hibira

django_hibira.broadcast_append(room, target="messages",
                               template="chat/_message.html", context={"message": message})
django_hibira.broadcast_update(room, target="count", html=str(room.messages.count()))
django_hibira.broadcast_replace(order, target=order, template="orders/_status.html",
                                context={"order": order})
django_hibira.broadcast_remove(room, target="message_12")
django_hibira.broadcast_refresh(dashboard)
```

The actions are `append`, `prepend`, `replace`, `update` (inner HTML),
`before`, `after`, `remove` and `refresh`. `target` is an element ID, or a model
instance for its `dom_id`; `targets=".unread-count"` hits every element that
matches a CSS selector. The fragment is `html=` or `template=` with `context=`.

A *stream* is anything pages can watch: a model instance (`chat.room:5`), a
model class (`chat.message`), a string, or several together
(`{% hibira_stream room "typing" %}`). Each stream maps to a private channel,
and `{% hibira_stream %}` renders the stream name signed with your
`SECRET_KEY`, so a browser can only watch streams your views rendered for it.

Broadcasts made inside a transaction are sent after it commits, and dropped if
it rolls back (`on_commit=False` sends at once). Delivery errors are logged to
the `django_hibira` logger and never break the request that saved the data.

### Skip the sender

htmx requests carry the browser's socket ID. Pass it on, and the browser that
made the change is left out (it usually swapped its own HTML already):

```python
django_hibira.broadcast_append(room, target="messages", html=html,
                               socket_id=django_hibira.socket_id(request))
```

Appending or prepending an element whose ID is already in the list replaces it,
so leaving `socket_id` out never shows a row twice.

### In the browser

New fragments are processed by htmx when it is on the page, and Alpine.js
picks them up on its own. `hibira:before-swap` (cancelable) and
`hibira:swapped` fire on the target element, and `hibira:refreshed` on the
document. `<hibira-stream>` gets a `connected` attribute while subscribed.
Inline `<script>` tags in fragments don't run.

## Your own channels and presence

`window.Hibira.client()` is the page's pusher-js client:

```javascript
const channel = Hibira.client().subscribe("presence-room.1")
channel.bind("pusher:member_added", (member) => console.log(member.info.name))
```

Private and presence subscriptions are signed by `POST /hibira/auth`, which
asks your function (CSRF protection applies, as on the rest of your site):

```python
# settings.py
HIBIRA = {"AUTHORIZE_CHANNEL": "chat.realtime.authorize"}

# chat/realtime.py
def authorize(request, channel):
    if not request.user.is_authenticated:
        return False
    if channel.startswith("presence-room."):
        return {"user_id": request.user.pk, "user_info": {"name": request.user.get_full_name()}}
    return channel == f"private-user.{request.user.pk}"
```

Send plain events to them from Python:

```python
django_hibira.trigger(f"private-user.{user.pk}", "invoice.paid", {"id": invoice.pk})
```

For anything else in the [Python SDK](https://github.com/hibira-io/python)
(batch events, channel info, push, approvals, AI streaming),
`django_hibira.get_client()` returns the configured `hibira.Client`.

## Webhooks

Add `https://your-site/hibira/webhooks` on your app page → Webhooks. Each
verified event runs your handlers (both the current and, during a secret
rotation, the previous secret are accepted):

```python
from django_hibira import on_webhook

@on_webhook("channel_vacated")
def room_emptied(event):
    Room.objects.filter(slug=event["channel"].removeprefix("presence-room.")).update(live=False)
```

The `django_hibira.webhook_received` signal carries every event too.

## Push notifications

Set `HIBIRA_PUSH_INSTANCE_ID` and `HIBIRA_PUSH_SECRET_KEY` (app page → Push
notifications), and `GET /hibira/push/token?user_id=<pk>` returns a user token
for the signed-in user, for `setUserId` in the web, Android and iOS push SDKs.
Send with `django_hibira.get_client().push_to_users([...], {...})`.

## Waiting room

Put a [Hibira waiting room](https://github.com/hibira-io/waiting-room) in front
of a ticket drop or launch page. Visitors without a pass are sent to the hosted
queue page; when it's their turn they come back with a signed pass, which is
checked and kept in an HttpOnly cookie.

```python
from django_hibira.waiting_room import waiting_room

@waiting_room("presale")
def drop(request):
    number = request.hibira_pass.number  # also ticket_id, expires_at
    ...
```

Or protect path prefixes for the whole site:

```python
MIDDLEWARE = [..., "django_hibira.waiting_room.WaitingRoomMiddleware"]
HIBIRA = {"WAITING_ROOMS": {"/drop/": "presale"}}
```

Non-GET requests without a pass get a `403`. Create the room (rate, start time,
`return_urls`) with the [waiting rooms API](https://github.com/hibira-io/pusher-server/blob/master/docs/waiting-rooms.md). A pass is valid
for 30 minutes by default and works in any browser; if each queue number may
check out once, record `request.hibira_pass.ticket_id` and refuse a repeat.
`verify_pass(token, secret, room=...)` checks a pass anywhere else.

Set `HIBIRA["WAITING_ROOM_FAIL_OPEN"] = True` (or `HIBIRA_WAITING_ROOM_FAIL_OPEN=1`)
to let visitors without a pass through when the waiting page can't be reached:
before sending a visitor to the queue, the middleware checks the room's status
URL (`WAITING_ROOM_FAIL_OPEN_TIMEOUT`, 1.5 s by default, cached for 15 s). A
timeout, network error or 5xx lets the request through with
`request.hibira_fail_open = True` and no `request.hibira_pass`. It is off by
default, so the queue stays strict unless you choose availability over order.
`@waiting_room("presale", fail_open=True)` turns it on for one view.

## Live Chat

Put the [Hibira Live Chat](https://hibira.io/live-chat) widget on your pages, and
let signed-in users chat as themselves:

```django
{% load hibira %}
...
{% hibira_live_chat %}
</body>
```

Set `HIBIRA["LIVECHAT_WORKSPACE"]` (or `HIBIRA_LIVECHAT_WORKSPACE`) to the
workspace ID from Live Chat › Settings › Widget. With
`HIBIRA["LIVECHAT_IDENTITY_SECRET"]` set too (Verified visitors, Starter plan
and up), a signed-in `request.user` is sent with `data-user-hash`, an HMAC of
their ID, so the inbox shows their name and email and nobody can pretend to be
them. Options: `{% hibira_live_chat color="#0a7" lang="ja" launcher=False %}`.
In an SPA, `django_hibira.livechat.identity(request.user)` returns the fields
for `HibiraLiveChat.identify()`.

## Live Django admin

Django's admin has no idea who else is using it. Two people open the same
record, both save, and the second save quietly undoes the first. A change
list stays as it was until someone reloads it.

`django_hibira.live_admin` fixes that for the stock admin and for themes such
as [django-unfold](https://github.com/unfoldadmin/django-unfold). Add one app
and one middleware ([Setup](#setup)); there are no templates to override and
nothing to build.

### Who's online

A count next to the user menu shows how many people have the admin open.
Click it for the list. A closed tab drops out at once, with no `last_seen`
writes and no polling.

![Three people online, listed under the online count in django-unfold](https://raw.githubusercontent.com/hibira-io/django/main/docs/admin/unfold-online.png)

### Who's here and edit locks

Avatars show everyone else on the same page. On a change form, the first
person to open it holds the edit lock: everyone who comes later sees who is
editing, and the form's fields and save buttons stay off so nobody saves over
anyone. When the editor leaves, the form unlocks by itself and says so.
"Edit anyway" is there for when it's needed. Only users with change
permission take the lock; view-only users are shown but never hold it.

![Mei Lin is editing this product, so saving is off for Ken until she leaves](https://raw.githubusercontent.com/hibira-io/django/main/docs/admin/classic-lock.png)

The same lock in django-unfold's dark theme:

![The lock banner in django-unfold, dark theme](https://raw.githubusercontent.com/hibira-io/django/main/docs/admin/unfold-dark-lock.png)

### Saved by someone else

When the record on a change form is saved or deleted anywhere else (another
admin, an API view, a Celery task, the shell), the form says who and when,
with a Reload button, before anyone edits a stale copy.

![Mei Lin saved this product just now; reload to see the changes before you edit](https://raw.githubusercontent.com/hibira-io/django/main/docs/admin/unfold-saved-by.png)

### Live change lists

Change lists refresh in place when rows are added, saved or deleted, and the
changed rows light up for a moment. Filters, search, sorting and paging stay
as they were, and the action checkboxes keep working. If someone has rows
ticked or is typing in a list-editable field, a "3 rows changed · Refresh"
pill waits instead of pulling the list from under them.

![The product list refreshed on its own after a colleague saved; the changed row is highlighted](https://raw.githubusercontent.com/hibira-io/django/main/docs/admin/classic-list-flash.png)

### Toasts

`notify(user, "...")` from a view, a signal, a Celery task or the shell shows
a toast on every admin page that user has open, with a title, a level and an
optional link.

![A New order toast in the corner of the admin](https://raw.githubusercontent.com/hibira-io/django/main/docs/admin/classic-toast.png)

### Setup

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "django.contrib.admin",
    "django_hibira",
    "django_hibira.live_admin",
]

MIDDLEWARE = [
    # ...
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_hibira.live_admin.middleware.LiveAdminMiddleware",
]
```

`django_hibira.urls` must be included (see [Install](#install)). That's all:
the middleware adds the scripts to admin pages for staff users. Each open
admin tab is one Hibira connection, so the free plan's 100 connections cover
most admin teams.

Every model registered in an admin site is live. To leave one out, set
`hibira_live = False` on its `ModelAdmin` (or `hibira_lock = False` to keep
everything but the lock), or list it in `HIBIRA["ADMIN"]["EXCLUDE"]`.

Lists and records are told about changes through `post_save` and
`post_delete`, once per model per transaction after it commits. Bulk changes
send no signals, so tell the admin yourself:

```python
from django_hibira.live_admin import changed, notify

Order.objects.filter(status="new").update(status="paid")
changed(Order)                       # change lists refresh
changed(Order, [order.pk])           # or name the rows

notify(order.assignee, f"Order {order.number} was paid", title="Orders",
       level="success", url=f"/admin/shop/order/{order.pk}/change/")
notify(User.objects.filter(is_staff=True), "Deploy at 17:00")
```

Toasts reach pages that are open now; use Django's messages or your own model
for anything that must be kept.

### Settings

All optional, in `HIBIRA["ADMIN"]`:

| Key | Default | |
|---|---|---|
| `ONLINE` | `True` | Online count and list |
| `PRESENCE` | `True` | Avatars of others on the page |
| `LOCKS` | `True` | Edit locks on change forms |
| `LIVE_LISTS` | `True` | Change lists refresh |
| `LIVE_RECORDS` | `True` | Change forms say when someone else saved |
| `NOTIFICATIONS` | `True` | `notify()` toasts |
| `EXCLUDE` | `[]` | `"app_label.model_name"` or `"app_label"` to leave out |
| `PERMISSION` | `is_active and is_staff` | Callable or dotted path taking `request` |
| `USER_INFO` | full name or username | Callable or dotted path taking `user`, returning `{"name": ..., "avatar": url}` |

Users see a record's room only with its view or change permission, and only
users with change permission take the lock. The lock is a courtesy shown in
the browser, not a database lock: it stops people saving over each other,
not a determined user.

## Settings

Everything goes in one optional `HIBIRA` dict. Connection settings fall back to
environment variables.

| Key | Environment | Default |
|---|---|---|
| `APP_ID`, `KEY`, `SECRET` | `HIBIRA_APP_ID`, `HIBIRA_APP_KEY`, `HIBIRA_APP_SECRET` | |
| `HOST`, `PORT`, `USE_TLS` | `HIBIRA_HOST`, `HIBIRA_PORT`, `HIBIRA_USE_TLS` | `ws.hibira.io`, 443, true |
| `PUSH_INSTANCE_ID`, `PUSH_SECRET_KEY`, `PUSH_ENDPOINT` | `HIBIRA_PUSH_*` | |
| `AUTHORIZE_CHANNEL` | | None (only streams can be subscribed to) |
| `PUSH_USER_ID` | | `request.user.pk` |
| `ON_COMMIT` | | `True` |
| `OVERSIZE` | | `"refresh"`: a fragment over the plan's message size limit becomes a page refresh; or `"log"`, `"raise"` |
| `ENABLED` | | on when the credentials are set; `False` turns sending off |
| `CLIENT_OPTIONS` | | `{}`, extra `hibira.Client` arguments such as `timeout` |
| `WAITING_ROOMS` | | `{}`, path prefix → room for `WaitingRoomMiddleware` |
| `WAITING_ROOM_FAIL_OPEN` | `HIBIRA_WAITING_ROOM_FAIL_OPEN` | `False`, let visitors in when the waiting page can't be reached |
| `WAITING_ROOM_FAIL_OPEN_TIMEOUT` | | `1.5` seconds for that check |
| `ADMIN` | | `{}`, see [Live Django admin](#live-django-admin) |
| `LIVECHAT_WORKSPACE`, `LIVECHAT_IDENTITY_SECRET` | `HIBIRA_LIVECHAT_WORKSPACE`, `HIBIRA_LIVECHAT_IDENTITY_SECRET` | none: `{% hibira_live_chat %}` renders nothing without a workspace |

Use the HOST shown on your app page if the app lives outside the default region.

## Testing

```python
from django_hibira.testing import capture_broadcasts

@pytest.mark.django_db(transaction=True)
def test_new_message_is_appended(room):
    with capture_broadcasts() as sent:
        Message.objects.create(room=room, body="hi")
    assert sent[0].action == "append"
    assert sent.for_stream(room)[0].html.count("hi") == 1
```

Inside `capture_broadcasts()` nothing is sent. Broadcasts wait for the commit,
which Django's `TestCase` never does: use `TransactionTestCase`,
`self.captureOnCommitCallbacks(execute=True)`, or pytest-django's
`transaction=True` / `django_capture_on_commit_callbacks`.

## Example

[`example/`](example) is a chat room with live messages and a "here now"
presence list. Two browsers, light and dark:

<img src="docs/chat-light.png" alt="Light browser" width="49%"> <img src="docs/chat-dark.png" alt="Dark browser" width="49%">

```sh
cd example
pip install -e ..
export HIBIRA_APP_ID=... HIBIRA_APP_KEY=... HIBIRA_APP_SECRET=...
python manage.py migrate && python manage.py runserver
```

## Development

```sh
pip install -e ".[test]"
pytest
```

## 中文摘要

django-hibira 讓一般的 Django（WSGI）專案不必架 Django Channels、ASGI 伺服器或 Redis，就能讓頁面即時更新。在 model 上加一行 `@broadcasts(to="room", target="messages")`，新增、修改、刪除資料時，所有開著該頁面的瀏覽器會自動插入、替換或移除對應的 HTML 片段；也可以用 `broadcast_append` 等函式從 view、Celery 任務或管理指令推送任何模板片段。廣播會等交易 commit 後才送出，並支援 htmx、Turbo 8、私有/presence 頻道授權、webhook 驗證與推播 token。到 [hibira.io/portal](https://hibira.io/portal) 建立 app（免費方案不需信用卡），設定 `HIBIRA_APP_ID`、`HIBIRA_APP_KEY`、`HIBIRA_APP_SECRET` 即可開始。

等候室（waiting room）：在搶票或限量開賣的 view 加上 `@waiting_room("presale")`，或在 `MIDDLEWARE` 加 `WaitingRoomMiddleware` 並設定 `HIBIRA["WAITING_ROOMS"]`，沒有 pass 的訪客會被導到 Hibira 託管的排隊頁，輪到時帶著簽名 pass 回來並存成 HttpOnly cookie。設定 `WAITING_ROOM_FAIL_OPEN = True` 後，若 Hibira 排隊頁連不上（逾時、網路錯誤或 5xx），訪客會直接放行（`request.hibira_fail_open`），預設關閉。

Live Chat：在頁尾加 `{% hibira_live_chat %}` 就會放上 Hibira Live Chat 聊天視窗；設定 `LIVECHAT_IDENTITY_SECRET` 後，已登入的使用者會以 HMAC 簽名的身分聊天，客服收件匣看得到他的姓名與 email，別人也無法冒充。

Django admin 即時功能：在 `INSTALLED_APPS` 加 `django_hibira.live_admin`、在 `MIDDLEWARE` 加 `LiveAdminMiddleware`，原生 admin 和 django-unfold 都能用，不用改模板。右上角顯示目前有誰在後台；同一頁有誰也在看會顯示頭像；先打開編輯頁的人取得編輯權，後來的人看到「某某正在編輯」，欄位和儲存按鈕先鎖住，對方一離開就自動解鎖（也可以按「仍要編輯」）。資料被別人（其他管理員、API、Celery、shell）存檔或刪除時，編輯頁會提示並提供重新載入；列表頁在有資料新增、修改、刪除時自動刷新並標示變動的列。程式裡呼叫 `notify(user, "...")` 就能在對方開著的後台頁面跳出通知。

## License

MIT
