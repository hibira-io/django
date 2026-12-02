/*! django-hibira live admin | MIT | https://hibira.io */
// Live Django admin over Hibira: who's online, who else is on the page,
// edit locks, records saved by someone else, change lists that refresh and
// toasts. LiveAdminMiddleware puts it on admin pages, with its settings in
// <script id="hibira-admin-config">.
;(function () {
  "use strict"

  var configEl = document.getElementById("hibira-admin-config")
  if (!configEl) return
  var cfg = JSON.parse(configEl.textContent)
  var S = cfg.strings
  var page = cfg.page || {}
  var me = cfg.me
  var client = null

  function fmt(text, vars) {
    return String(text).replace(/%\((\w+)\)s/g, function (_, key) {
      return vars && vars[key] != null ? vars[key] : ""
    })
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag)
    if (cls) node.className = cls
    if (text != null) node.textContent = text
    return node
  }

  function hue(id) {
    var h = 0
    String(id).split("").forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) % 100003 })
    return Math.round((h * 137.508) % 360)
  }

  function avatar(info, id, extra) {
    var node = el("span", "hibira-avatar" + (extra ? " " + extra : ""))
    node.title = info.name
    node.style.setProperty("--hibira-hue", hue(id))
    if (info.avatar) {
      var img = el("img")
      img.src = info.avatar
      img.alt = ""
      node.appendChild(img)
    } else {
      node.textContent = info.initials || "?"
    }
    return node
  }

  function subscribe(name) {
    if (name.indexOf("presence-") === 0) window.Hibira.authParams[name] = { since: cfg.since }
    return client.subscribe(name)
  }

  function membersOf(channel) {
    var list = []
    channel.members.each(function (m) { list.push(m) })
    return list
  }

  // A row at the top of the page for avatars and banners.
  var bar = null
  function getBar() {
    if (bar) return bar
    bar = el("div", "hibira-bar")
    var host = document.getElementById("content-main") || document.getElementById("content") || document.body
    // The stock admin floats History / Add buttons at the top right.
    var tools = host.querySelector(":scope > .object-tools")
    host.insertBefore(bar, tools ? tools.nextSibling : host.firstChild)
    return bar
  }

  var banner = null
  function showBanner(kind, text, hint, actions) {
    hideBanner()
    banner = el("div", "hibira-banner hibira-banner-" + kind)
    banner.setAttribute("role", kind === "info" ? "status" : "alert")
    var body = el("div", "hibira-banner-body")
    body.appendChild(el("strong", null, text))
    if (hint) body.appendChild(el("span", null, " " + hint))
    banner.appendChild(body)
    ;(actions || []).forEach(function (a) {
      var button = el("button", "hibira-button" + (a.primary ? " hibira-button-primary" : ""), a.label)
      button.type = "button"
      button.addEventListener("click", a.run)
      banner.appendChild(button)
    })
    getBar().appendChild(banner)
  }

  function hideBanner() {
    if (banner) banner.remove()
    banner = null
  }

  function relativeTime(ms) {
    var seconds = Math.round((Date.now() - ms) / 1000)
    if (seconds < 45 || !window.Intl || !Intl.RelativeTimeFormat) return S.justNow
    var rtf = new Intl.RelativeTimeFormat(document.documentElement.lang || undefined, { numeric: "auto" })
    if (seconds < 3600) return rtf.format(-Math.round(seconds / 60), "minute")
    return rtf.format(-Math.round(seconds / 3600), "hour")
  }

  // ---- Who's online -------------------------------------------------------

  function online() {
    if (!cfg.online) return
    var wrap = el("div", "hibira-online")
    var button = el("button", "hibira-online-button")
    button.type = "button"
    button.setAttribute("aria-expanded", "false")
    var dot = el("span", "hibira-dot")
    var label = el("span", "hibira-online-label", "")
    button.appendChild(dot)
    button.appendChild(label)
    var panel = el("div", "hibira-online-panel")
    panel.hidden = true
    wrap.appendChild(button)
    wrap.appendChild(panel)
    placeOnline(wrap)

    button.addEventListener("click", function (event) {
      event.stopPropagation()
      panel.hidden = !panel.hidden
      button.setAttribute("aria-expanded", String(!panel.hidden))
    })
    document.addEventListener("click", function (event) {
      if (!wrap.contains(event.target)) {
        panel.hidden = true
        button.setAttribute("aria-expanded", "false")
      }
    })

    var channel = subscribe(cfg.online)
    function render() {
      var list = membersOf(channel)
      label.textContent = fmt(S.online, { count: list.length })
      panel.replaceChildren(el("div", "hibira-online-title", S.onlineTitle))
      list.sort(function (a, b) { return a.id === me.id ? -1 : b.id === me.id ? 1 : a.info.name.localeCompare(b.info.name) })
      list.forEach(function (m) {
        var row = el("div", "hibira-online-row")
        row.appendChild(avatar(m.info, m.id))
        row.appendChild(el("span", null, m.info.name + (m.id === me.id ? " (" + S.you + ")" : "")))
        panel.appendChild(row)
      })
    }
    channel.bind("pusher:subscription_succeeded", render)
    channel.bind("pusher:member_added", render)
    channel.bind("pusher:member_removed", render)

    function state() {
      var connected = client.connection.state === "connected"
      dot.classList.toggle("hibira-dot-off", !connected)
      button.title = connected ? S.connected : S.disconnected
    }
    client.connection.bind("state_change", state)
    state()
  }

  function placeOnline(node) {
    var classic = document.getElementById("user-tools")
    if (classic) {
      classic.insertBefore(node, classic.firstChild)
      return
    }
    var unfold = document.querySelector("#header-inner > div")
    if (unfold && unfold.lastElementChild) {
      node.classList.add("hibira-online-unfold")
      unfold.insertBefore(node, unfold.lastElementChild)
      return
    }
    node.classList.add("hibira-online-floating")
    document.body.appendChild(node)
  }

  // ---- Who else is here ---------------------------------------------------

  function renderAvatars(container, channel, holderId) {
    var others = membersOf(channel).filter(function (m) { return m.id !== me.id })
    container.replaceChildren()
    container.hidden = others.length === 0
    if (!others.length) return
    container.appendChild(el("span", "hibira-avatars-label", holderId && holderId !== me.id ? S.editors : S.viewing))
    others.sort(function (a, b) { return a.info.since - b.info.since })
    others.forEach(function (m) {
      container.appendChild(avatar(m.info, m.id, m.id === holderId ? "hibira-avatar-editing" : ""))
    })
  }

  function room() {
    if (!page.room) return
    var channel = subscribe(page.room)
    var avatars = el("div", "hibira-avatars")
    avatars.hidden = true
    getBar().appendChild(avatars)
    function render() { renderAvatars(avatars, channel, null) }
    channel.bind("pusher:subscription_succeeded", render)
    channel.bind("pusher:member_added", render)
    channel.bind("pusher:member_removed", render)
  }

  // ---- Change form: edit lock and saved-by-someone-else ------------------

  function record() {
    if (page.kind !== "change" || !page.record) return
    var form = findForm()
    var channel = subscribe(page.record)
    var avatars = el("div", "hibira-avatars")
    avatars.hidden = true
    getBar().appendChild(avatars)

    var locked = false
    var overridden = false
    var wasLocked = false
    var holderName = null
    var stale = null // { by, at, deleted }

    function holder() {
      var best = null
      membersOf(channel).forEach(function (m) {
        if (!m.info.edit) return
        if (!best || m.info.since < best.info.since || (m.info.since === best.info.since && m.id < best.id)) best = m
      })
      return best
    }

    function render() {
      var h = page.locking ? holder() : null
      if (page.presence !== false) renderAvatars(avatars, channel, h && h.id)
      var shouldLock = !!(page.lock && h && h.id !== me.id && !overridden)
      if (shouldLock) holderName = h.info.name
      setLocked(shouldLock)
      if (stale) return showStale()
      if (shouldLock) {
        showBanner("warning", fmt(S.editingBy, { name: h.info.name, model: page.verbose }), S.lockedHint, [
          { label: S.editAnyway, run: function () { overridden = true; render() } },
        ])
      } else if (wasLocked && page.lock && h && h.id === me.id) {
        wasLocked = false
        showBanner("info", fmt(S.yourTurn, { name: holderName || "" }), null, [
          { label: S.dismiss, run: hideBanner },
        ])
      } else if (banner && banner.classList.contains("hibira-banner-warning")) {
        hideBanner()
      }
    }

    function showStale() {
      var vars = { name: stale.by ? stale.by.name : "", model: page.verbose, time: relativeTime(stale.at) }
      if (stale.deleted) {
        setLocked(true)
        showBanner("error", fmt(stale.by ? S.deletedBy : S.deletedSomeone, vars), null, [])
        return
      }
      showBanner("warning", fmt(stale.by ? S.savedBy : S.savedSomeone, vars), S.savedHint, [
        { label: S.reload, primary: true, run: function () { location.reload() } },
      ])
    }

    function setLocked(value) {
      if (value === locked || !form) {
        locked = value
        return
      }
      locked = value
      if (value) wasLocked = true
      form.classList.toggle("hibira-locked", value)
      Array.prototype.forEach.call(form.querySelectorAll("input, select, textarea, button"), function (field) {
        if (field.type === "hidden") return
        if (value) {
          if (field.disabled) return
          field.disabled = true
          field.setAttribute("data-hibira-disabled", "")
        } else if (field.hasAttribute("data-hibira-disabled")) {
          field.disabled = false
          field.removeAttribute("data-hibira-disabled")
        }
      })
    }

    if (form) {
      form.addEventListener("submit", function (event) {
        if (locked) event.preventDefault()
      }, true)
    }

    channel.bind("pusher:subscription_succeeded", render)
    channel.bind("pusher:member_added", render)
    channel.bind("pusher:member_removed", render)

    if (page.list) {
      onChanges(page.list, function (data) {
        if (data.by && data.by.id === me.id) return
        data.changes.forEach(function (c) {
          if (c.pk !== page.pk) return
          stale = { by: data.by, at: data.at, deleted: c.action === "deleted" }
        })
        if (stale) render()
      })
    }
  }

  function findForm() {
    var main = document.getElementById("content-main") || document
    var forms = main.querySelectorAll("form")
    for (var i = 0; i < forms.length; i++) {
      if (forms[i].querySelector('[type="submit"], [name="_save"]')) return forms[i]
    }
    return forms[0] || null
  }

  // ---- Change list: refresh when rows change ------------------------------

  var listChannels = {}
  function onChanges(name, fn) {
    var channel = listChannels[name] || (listChannels[name] = subscribe(name))
    channel.bind("changed", fn)
  }

  function list() {
    if (page.kind !== "list" || !page.list) return
    var pending = []
    var timer = null
    var dirty = false
    var pill = null

    document.addEventListener("input", function (event) {
      var form = document.getElementById("changelist-form")
      if (form && form.contains(event.target) && event.target.name !== "_selected_action" && event.target.id !== "action-toggle") dirty = true
    })

    function busy() {
      var form = document.getElementById("changelist-form")
      if (!form) return true
      if (dirty) return true
      if (form.querySelector('input[name="_selected_action"]:checked')) return true
      var active = document.activeElement
      return !!(active && active !== document.body && form.contains(active) && /INPUT|SELECT|TEXTAREA/.test(active.tagName))
    }

    function schedule() {
      clearTimeout(timer)
      if (document.hidden) return
      if (busy()) return showPill()
      timer = setTimeout(refresh, 250 + Math.random() * 400)
    }

    function showPill() {
      var count = pending.reduce(function (n, d) { return n + (d.refresh ? 1 : d.changes.length) }, 0)
      if (!pill) {
        pill = el("div", "hibira-pill")
        pill.setAttribute("role", "status")
        getBar().appendChild(pill)
      }
      pill.replaceChildren(el("span", null, count === 1 ? S.update : fmt(S.updates, { count: count })))
      var button = el("button", "hibira-button hibira-button-primary", S.refresh)
      button.type = "button"
      button.addEventListener("click", function () { dirty = false; refresh() })
      pill.appendChild(button)
    }

    function refresh() {
      var batch = pending
      pending = []
      fetch(location.href, { headers: { "X-Hibira-Refresh": "1" }, credentials: "same-origin" })
        .then(function (response) { return response.ok ? response.text() : null })
        .then(function (html) {
          if (html == null) return
          var doc = new DOMParser().parseFromString(html, "text/html")
          var next = doc.getElementById("changelist-form")
          var current = document.getElementById("changelist-form")
          if (!next || !current) return
          current.replaceWith(document.adoptNode(next))
          dirty = false
          if (pill) { pill.remove(); pill = null }
          flash(batch)
          // The stock admin binds its action checkboxes once; bind the new ones.
          var boxes = document.querySelectorAll("tr input.action-select")
          if (boxes.length && typeof window.Actions === "function") {
            // django-unfold's actions.js scopes itself with options.parent.
            var wrapper = document.getElementById("changelist-form").closest(".result-list-wrapper")
            try { window.Actions(boxes, wrapper ? { parent: wrapper } : undefined) } catch (e) {}
          }
          document.dispatchEvent(new CustomEvent("hibira:admin-refreshed", { detail: { changes: batch } }))
        })
        .catch(function () { pending = batch.concat(pending) })
    }

    function flash(batch) {
      batch.forEach(function (data) {
        data.changes.forEach(function (c) {
          if (c.action === "deleted") return
          var box = document.querySelector('#changelist-form input[name="_selected_action"][value="' + CSS.escape(c.pk) + '"]')
          var row = box && box.closest("tr")
          if (!row) return
          row.classList.add("hibira-flash")
          if (data.by) row.title = fmt(S.savedBy, { name: data.by.name, model: page.verbose, time: S.justNow })
          setTimeout(function () { row.classList.remove("hibira-flash") }, 2400)
        })
      })
    }

    onChanges(page.list, function (data) {
      pending.push(data)
      schedule()
    })
    document.addEventListener("visibilitychange", function () { if (!document.hidden && pending.length) schedule() })
    document.addEventListener("change", function (event) {
      if (event.target.name === "_selected_action" && pending.length && !busy()) schedule()
    })
  }

  // ---- Toasts ------------------------------------------------------------

  function notifications() {
    if (!cfg.notifications) return
    var stack = el("div", "hibira-toasts")
    stack.setAttribute("aria-live", "polite")
    document.body.appendChild(stack)
    client.subscribe(cfg.notifications).bind("notification", function (data) {
      var toast = el(data.url ? "a" : "div", "hibira-toast hibira-toast-" + (data.level || "info"))
      if (data.url) toast.href = data.url
      if (data.title) toast.appendChild(el("strong", null, data.title))
      toast.appendChild(el("span", null, data.message))
      var close = el("button", "hibira-toast-close", "×")
      close.type = "button"
      close.setAttribute("aria-label", S.dismiss)
      close.addEventListener("click", function (event) { event.preventDefault(); toast.remove() })
      toast.appendChild(close)
      stack.appendChild(toast)
      setTimeout(function () { toast.remove() }, 8000)
    })
  }

  function init() {
    if (!window.Hibira) return
    client = window.Hibira.client()
    online()
    room()
    record()
    list()
    notifications()
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init)
  else init()
})()
