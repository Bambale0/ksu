(() => {
  "use strict";
  const key = "__roxy_browser_init_data_v1";
  const query = new URLSearchParams(location.search);
  const approved = new URLSearchParams();
  for (const name of ["startapp", "start_payload", "ref"]) {
    const value = query.get(name);
    if (value && value.length <= 256) approved.set(name, value);
  }
  const trend = query.get("trend") || "";
  const validTrend = /^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(trend);
  const requestedPayment = query.get("section") === "payments" && !validTrend;
  const target = new URL(validTrend ? "/mini-app/trend/" : requestedPayment ? "/mini-app/payments/" : "/mini-app/", location.origin);
  if (requestedPayment && ["card","cryptobot"].includes(query.get("provider"))) target.searchParams.set("provider",query.get("provider"));
  if (validTrend) target.searchParams.set("id", trend);
  else {
    const tool = query.get("tool") || "";
    if (["partners","profile"].includes(query.get("section"))) {
      target.searchParams.set("route",query.get("section"));
    } else if (["photo","video","text","own-photo","reference"].includes(tool)) {
      target.searchParams.set("route","create");
      if (tool === "video") target.searchParams.set("create_media","video");
      else if (tool === "photo" || tool === "own-photo") target.searchParams.set("create_media","image");
    }
  }
  for (const [name, value] of approved) target.searchParams.set(name, value);
  const resumeKey = "__roxy_browser_resume_v1";
  function resumeDestination() {
    if (query.get("resume") !== "1") return "";
    try {
      const raw = sessionStorage.getItem(resumeKey) || "";
      if (!raw.startsWith("/mini-app/") || raw.startsWith("//")) return "";
      const url = new URL(raw, location.origin);
      if (url.origin !== location.origin || !/^\/mini-app\/(?:[a-z-]+\/)?$/.test(url.pathname)) return "";
      for (const [name, value] of approved) {
        if (url.searchParams.get(name) !== value) return "";
      }
      const safe = new URLSearchParams();
      for (const name of ["route", "id", "token", "generation", "action", "action_context_id", "create_media", "startapp", "start_payload", "ref", "onboarding", "start", "tgWebAppStartParam", "model", "model_id", "media", "tab", "source", "surface", "scenario", "mode", "workflow", "provider"]) {
        const value = url.searchParams.get(name);
        if (value && value.length <= 512) safe.set(name, value);
      }
      const search = safe.toString();
      return url.pathname + (search ? "?" + search : "");
    } catch { return ""; }
  }
  function clearResume() {
    try { sessionStorage.removeItem(resumeKey); } catch {}
  }
  const resumed = resumeDestination();
  const destination = resumed || target.pathname + target.search;
  const payment = new URL(destination, location.origin).pathname === "/mini-app/payments/";
  const status = document.getElementById("login-status");
  const widget = document.getElementById("login-widget");
  const retry = document.getElementById("login-retry");
  const proceed = document.getElementById("login-continue");
  const hint = document.getElementById("login-target");
  const extra = document.getElementById("login-extra");
  const invitation = document.getElementById("login-invitation");
  const invitationLink = document.getElementById("login-invitation-link");
  const oauthError = document.getElementById("login-oauth-error");
  const yandex = document.getElementById("login-yandex");
  const google = document.getElementById("login-google");
  const emailForm = document.getElementById("login-email-form");
  const codeForm = document.getElementById("login-code-form");
  const emailInput = document.getElementById("login-email");
  const codeInput = document.getElementById("login-code");
  const link = document.getElementById("login-link");
  const logout = document.getElementById("login-logout");
  let useWeb = false;
  let linkMode = false;
  let cookieSession = false;
  let pendingEmail = "";
  let busy = false;
  let loading = false;
  if (["google", "yandex"].includes(query.get("error"))) {
    oauthError.textContent = "Вход не завершён. Попробуй снова или выбери другой способ входа.";
    oauthError.hidden = false;
  }
  if (validTrend || payment) hint.hidden = false;
  if (payment) { hint.textContent = "После подтверждения откроется пополнение ROX."; proceed.textContent = "Открыть пополнение ↗"; }

  function message(text, error = false) {
    status.textContent = text;
    status.setAttribute("role", error ? "alert" : "status");
    retry.hidden = !error;
  }
  function savedCredential() {
    try {
      const raw = JSON.parse(sessionStorage.getItem(key) || "null");
      if (typeof raw?.initData === "string" && raw.initData && Number.isFinite(raw.expiresAt) && raw.expiresAt > Date.now()) return raw.initData;
      sessionStorage.removeItem(key);
    } catch {}
    return "";
  }
  async function existingSession() {
    const web = await fetch("/api/v1/web-auth/me", {credentials:"same-origin",cache:"no-store"});
    if (web.status !== 404) {
      if (!web.ok) throw new Error("session unavailable");
      const session = await web.json();
      if (session.authenticated === true) {
        sessionStorage.removeItem(key);
        cookieSession = true;
        linkMode = query.get("mode") === "link";
        logout.hidden = false;
        if (linkMode) return false;
        proceed.href = destination;
        proceed.addEventListener("click", clearResume, {once:true});
        proceed.hidden = false;
        link.hidden = false;
        message("Ты уже вошёл в аккаунт. Продолжи в студии.");
        return true;
      }
    }
    const credential = savedCredential();
    if (!credential) return false;
    const result = await fetch("/api/v1/me", {credentials:"same-origin",cache:"no-store",headers:{"X-Telegram-Init-Data":credential}});
    if (result.ok && query.get("mode") !== "link") {
      proceed.href = destination;
      proceed.addEventListener("click", clearResume, {once:true});
      proceed.hidden = false;
      logout.hidden = false;
      message("Ты уже вошёл в аккаунт. Продолжи в студии.");
      return true;
    }
    if (result.status === 401 || result.status === 403) sessionStorage.removeItem(key);
    return false;
  }
  function showInvitation(bot) {
    if (linkMode || !/^[A-Za-z0-9_]{5,32}$/.test(bot)) return;
    const params = new URL(destination, location.origin).searchParams;
    const launch = ["start_payload", "startapp", "start", "tgWebAppStartParam"]
      .map(name => params.get(name)).find(Boolean);
    const rawRef = params.get("ref") || "";
    const payload = launch || (/^[1-9]\d{0,18}$/.test(rawRef) ? "ref_" + rawRef : rawRef);
    if (!/^ref_[1-9]\d{0,18}$/i.test(payload)) return;
    invitationLink.href = "https://t.me/" + bot + "?start=" + payload.toLowerCase();
    invitation.hidden = false;
  }

  function setOAuthLink(button, provider) {
    button.href = "/api/v1/web-auth/" + provider + "/start?" +
      new URLSearchParams({next:destination,...(linkMode?{link:"true"}:{})});
    button.onclick = () => {
      try { sessionStorage.setItem(resumeKey, destination); } catch {}
    };
    button.hidden = false;
  }

  const approvalRoot = "/api/v1/browser-auth/approval";
  let pollTimer;
  let deadline = 0;
  let generation = 0;

  async function requestApproval(path, payload) {
    const response = await fetch(approvalRoot + path, {
      credentials: "same-origin", cache: "no-store",
      ...(payload !== undefined ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)} : {}),
      signal: AbortSignal.timeout(10000),
    });
    if (response.status === 404) return null;
    if (!response.ok) throw new Error("approval unavailable");
    return response.json();
  }
  function stopPolling() { generation++; clearTimeout(pollTimer); }
  function showStart() {
    stopPolling();
    widget.replaceChildren();
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button button-primary";
    button.textContent = "Войти через Telegram";
    button.onclick = async () => {
      if (busy) return;
      busy = true;
      button.disabled = true;
      try {
        const ticket = await requestApproval("/start", {purpose:payment ? "payments" : "studio"});
        showTicket(ticket);
      } catch { message("Не удалось создать запрос. Попробуй снова.",true); }
      finally { busy=false; button.disabled=false; }
    };
    widget.append(button);
    message("Подтверди вход через Telegram в чате бота.");
  }
  function showTicket(ticket) {
    if (!ticket || !["pending","approved"].includes(ticket.status) || !/^\d{6}$/.test(ticket.code) ||
        !/^https:\/\/t\.me\/[A-Za-z0-9_]{5,32}\?start=auth_[A-Za-z0-9_-]{43}$/.test(ticket.url) ||
        !Number.isFinite(ticket.expires_in) || ticket.expires_in <= 0 || ticket.expires_in > 300) throw new Error("invalid ticket");
    stopPolling();
    const version = generation;
    deadline = Date.now() + ticket.expires_in*1000;
    widget.replaceChildren();
    const panel = document.createElement("div");
    panel.className = "approval-panel";
    const label = document.createElement("p");
    label.textContent = "Сверь код на сайте и в Telegram:";
    const code = document.createElement("strong");
    code.className = "approval-code";
    code.textContent = ticket.code;
    const link = document.createElement("a");
    link.className = "button button-primary";
    link.href = ticket.url;
    // Direct user-initiated link, no async about:blank popup. Keep the polling tab.
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Открыть Telegram ↗";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "button button-outline";
    cancel.textContent = "Отменить вход";
    cancel.onclick = async () => {
      if (busy) return;
      stopPolling();
      cancel.disabled = true;
      try { await requestApproval("/cancel", {}); showStart(); message("Вход отменён."); }
      catch { showStart(); message("Не подтверждай старый запрос. Попробуй заново.",true); }
    };
    panel.append(label,code,link,cancel);
    widget.append(panel);
    message("Подтверди запрос в личном чате ROXY и вернись сюда. Код действует 5 минут.");
    async function poll() {
      if (version !== generation) return;
      if (Date.now() >= deadline) { showStart(); message("Запрос истёк. Создай новый.",true); return; }
      try {
        const result = await requestApproval("/status");
        if (version !== generation) return;
        if (result?.status === "approved") {
          busy = true;
          cancel.disabled = true;
          message("Вход подтверждён. Открываем ROXY…");
          const claimed = await requestApproval(useWeb ? "/claim-web" : "/claim", useWeb ? {next:destination} : {});
          if (version !== generation) return;
          if (!claimed?.ok) throw new Error("claim failed");
          if (useWeb) {
            if (claimed.web_session !== true || typeof claimed.user_id !== "string") throw new Error("web session unavailable");
            sessionStorage.removeItem(key);
          } else {
            if (typeof claimed.init_data !== "string" || !claimed.init_data ||
                !Number.isFinite(claimed.expires_in) || claimed.expires_in <= 0) throw new Error("claim failed");
            sessionStorage.setItem(key, JSON.stringify({initData:claimed.init_data,expiresAt:Date.now()+claimed.expires_in*1000}));
          }
          stopPolling();
          clearResume();
          location.replace(claimed.purpose === "payments" && !payment ? "/mini-app/payments/" : destination);
          return;
        }
        if (result?.status !== "pending") { showStart(); message("Запрос отклонён или уже использован.",true); return; }
      } catch {
        if (version === generation) message("Проверяем соединение. Вернись сюда после подтверждения.");
      } finally { busy = false; cancel.disabled = false; }
      if (version === generation) pollTimer = setTimeout(poll,1500);
    }
    void poll();
  }

  async function send(path, payload) {
    const response = await fetch(path,{method:"POST",credentials:"same-origin",cache:"no-store",headers:{"Accept":"application/json","Content-Type":"application/json"},body:JSON.stringify(payload)});
    const data = await response.json();
    if (!response.ok || data.ok !== true) throw new Error("request failed");
    return data;
  }
  function finishWebLogin() {
    sessionStorage.removeItem(key);
    clearResume();
    location.assign(linkMode ? "/login?linked=1" : destination);
  }
  emailForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || !useWeb || !emailForm.checkValidity()) return;
    busy = true;
    const button = emailForm.querySelector("button");
    button.disabled = true;
    try {
      const email = emailInput.value.trim();
      await send("/api/v1/web-auth/email/request",{email});
      pendingEmail = email;
      codeForm.hidden = false;
      codeInput.focus();
      message("Код отправлен. Он действителен 10 минут.");
    } catch { message("Не удалось отправить код. Попробуй позже.",true); }
    finally { busy = false; button.disabled = false; }
  });
  codeForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || !useWeb || !pendingEmail || !codeForm.checkValidity()) return;
    busy = true;
    const button = codeForm.querySelector("button");
    button.disabled = true;
    try {
      await send("/api/v1/web-auth/email/verify",{email:pendingEmail,code:codeInput.value.trim(),link:linkMode,next:destination});
      finishWebLogin();
    } catch { message("Не удалось подтвердить код или привязать аккаунт. Запроси новый код.",true); }
    finally { busy = false; button.disabled = false; }
  });
  logout.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    logout.disabled = true;
    try {
      if (cookieSession) await send("/api/v1/web-auth/logout",{});
      sessionStorage.removeItem(key);
      location.replace("/login");
    } catch { message("Сервер не подтвердил выход. Повтори попытку.",true); }
    finally { busy = false; logout.disabled = false; }
  });
  window.onRoxyTelegramAuth = async (user) => {
    if (busy) return;
    busy = true;
    message("Входим в ROXY…");
    try {
      if (useWeb) {
        await send("/api/v1/web-auth/telegram",{telegram_auth:user,link:linkMode,next:destination});
        finishWebLogin();
        return;
      }
      const response = await fetch("/api/v1/browser-auth", {
        method:"POST", credentials:"same-origin", cache:"no-store",
        headers:{"Accept":"application/json","Content-Type":"application/json"},
        body:JSON.stringify({telegram_auth:user}),
      });
      const payload = await response.json();
      const ttl = Number(payload.expires_in);
      if (!response.ok || !payload.ok || typeof payload.init_data !== "string" || !payload.init_data || !Number.isFinite(ttl) || ttl <= 0) throw new Error("invalid auth response");
      sessionStorage.setItem(key, JSON.stringify({initData:payload.init_data,expiresAt:Date.now()+ttl*1000}));
      clearResume();
      location.assign(destination);
    } catch {
      message("Не удалось войти. Повтори вход через Telegram.", true);
    } finally { busy = false; }
  };
  async function load() {
    if (loading || busy) return;
    loading = true;
    retry.hidden = true;
    proceed.hidden = true;
    widget.replaceChildren();
    extra.hidden = true;
    invitation.hidden = true;
    yandex.hidden = true;
    google.hidden = true;
    emailForm.hidden = true;
    codeForm.hidden = true;
    link.hidden = true;
    logout.hidden = true;
    linkMode = false;
    cookieSession = false;
    message("Подключаем безопасный вход…");
    try {
      stopPolling();
      if (await existingSession()) return;
      let response = await fetch("/api/v1/web-auth/config",{credentials:"same-origin",cache:"no-store",headers:{Accept:"application/json"}});
      useWeb = response.status !== 404;
      if (!useWeb) {
        const ticket = await requestApproval("/status");
        if (ticket !== null) {
          if (["pending","approved"].includes(ticket.status)) showTicket(ticket);
          else showStart();
          return;
        }
        response = await fetch("/api/v1/browser-auth/config",{credentials:"same-origin",cache:"no-store",headers:{Accept:"application/json"}});
      }
      if (!response.ok) throw new Error("unavailable login");
      const config = await response.json();
      const providers = useWeb ? config.providers || {} : {telegram:true};
      const bot = String(config.bot_username || "").replace(/^@/,"");
      if (providers.telegram) showInvitation(bot);
      if (providers.yandex) setOAuthLink(yandex, "yandex");
      if (providers.google) setOAuthLink(google, "google");
      if (providers.email) emailForm.hidden = false;
      extra.hidden = !providers.email && !providers.yandex && !providers.google;
      if (!providers.telegram) {
        message(extra.hidden ? "Способы входа пока недоступны." : "Выбери доступный способ входа.",extra.hidden);
        return;
      }
      if (useWeb && !linkMode) {
        const ticket = await requestApproval("/status");
        if (ticket !== null) {
          if (["pending","approved"].includes(ticket.status)) showTicket(ticket);
          else showStart();
          return;
        }
      }
      // Explicit Telegram linking retains its independently verified widget proof.
      if (!response.ok || !/^[A-Za-z0-9_]{5,32}$/.test(bot)) throw new Error("unavailable login");
      const script = document.createElement("script");
      script.async = true;
      script.src = "https://telegram.org/js/telegram-widget.js?22";
      script.setAttribute("data-telegram-login",bot);
      script.setAttribute("data-size","large");
      script.setAttribute("data-radius","14");
      script.setAttribute("data-userpic","false");
      script.setAttribute("data-onauth","onRoxyTelegramAuth(user)");
      script.onload = () => message("Подтверди вход через Telegram.");
      script.onerror = () => message("Виджет Telegram недоступен. Попробуй ещё раз.",true);
      widget.appendChild(script);
    } catch { message("Не удалось подключить вход. Проверь соединение и попробуй ещё раз.",true); }
    finally { loading = false; }
  }
  retry.addEventListener("click",load);
  void load();
})();
