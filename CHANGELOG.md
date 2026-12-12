# Changelog

## Unreleased (0.6.0)

- **Chat in your own database** (`django_hibira.chat`): a customer-managed chat backend that implements the shared customer-managed chat spec v1.1 (hibira-io/chat-ui `spec/`). Conversations (direct and group), members and roles, messages (idempotent `client_id`, gap-free `seq`, sync with `after` + `since_rev`, history, edit, delete, replies, mentions, system messages, search), read receipts and unread counts, reactions and attachments on your `STORAGES` backend, all through the Django ORM with your users. Hints (`seq`/`rev` only, never message text) go through a transactional outbox: published after commit, retried by `manage.py hibira_chat_outbox` with leases, exponential backoff and a dead letter. Channel auth for `private-chat.*`, `presence-chat.*` and `private-chat-user.*` through `/hibira/auth` and `<prefix>/auth`. Tenant scoping, policy hook, rate limits, Django admin, `hibira_chat_install` and `hibira_chat_prune`. Passes the conformance suite on SQLite, PostgreSQL and MySQL in CI.
- Live Chat's widget script now loads from `https://api.hibira.io/live-chat/w/v1.js`, Live Chat's new address. The old `https://chat.hibira.io/w/v1.js` keeps working; sites with a Content Security Policy should allow `https://api.hibira.io`.

## 0.5.0

- Live Django admin (`django_hibira.live_admin` + `LiveAdminMiddleware`), for the stock admin and django-unfold without template overrides: who's online, avatars of others on the same page, edit locks on change forms (first editor holds it, others are read-only until they leave, "Edit anyway" to override), a banner when a record is saved or deleted elsewhere, change lists that refresh in place and highlight changed rows, and `notify()` toasts. `changed()` for bulk updates. Settings in `HIBIRA["ADMIN"]`; `hibira_live` / `hibira_lock` on a `ModelAdmin` to opt out.
- `window.Hibira.authParams` adds fields to the `/hibira/auth` request for a channel.

## 0.4.0

- Waiting rooms: `WAITING_ROOM_FAIL_OPEN` (off by default) lets visitors without a pass through when the Hibira waiting page can't be reached (timeout, network error or 5xx, checked with a 1.5 s timeout and cached 15 s). `request.hibira_fail_open` marks those requests; `@waiting_room(..., fail_open=True)` turns it on per view.

## 0.3.0

- Live Chat: `{% hibira_live_chat %}` puts the Hibira Live Chat widget on the page; with `HIBIRA["LIVECHAT_IDENTITY_SECRET"]` the signed-in user is a verified visitor (`data-user-hash`). `django_hibira.livechat.identity()` and `user_hash()` for SPAs.

## 0.2.0

- Waiting rooms: `@waiting_room("presale")` view decorator and
  `WaitingRoomMiddleware` (`HIBIRA["WAITING_ROOMS"]`) send visitors without a
  pass to the Hibira queue and let them in with a signed pass kept in an
  HttpOnly cookie. `verify_pass()` checks a pass anywhere.

## 0.1.0

- Live HTML over Hibira: `broadcast_append`, `_prepend`, `_replace`,
  `_update`, `_before`, `_after`, `_remove` and `_refresh` send template
  fragments to every page with `{% hibira_stream %}`. No Django Channels, ASGI
  server or Redis needed.
- `@broadcasts` model decorator: creates append, updates replace, deletes
  remove (or `refresh=True` for page refreshes).
- Broadcasts wait for the transaction to commit; delivery errors are logged.
- Fragments over the plan's message size limit become a page refresh
  (`HIBIRA["OVERSIZE"]`).
- Channel auth for your own private and presence channels
  (`HIBIRA["AUTHORIZE_CHANNEL"]`, `POST /hibira/auth`).
- Verified webhooks, including the previous secret during rotation
  (`on_webhook`, `webhook_received`, `POST /hibira/webhooks`).
- Push user tokens (`GET /hibira/push/token`).
- `{% hibira_scripts %}`, `{% hibira_stream %}`, `{% dom_id %}`; browser script
  with htmx and Turbo 8 support, pusher-js 8.6.0 bundled.
- `manage.py hibira_check`, system checks, `django_hibira.testing.capture_broadcasts`.
