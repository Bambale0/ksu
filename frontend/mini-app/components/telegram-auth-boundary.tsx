"use client";

import { type ReactNode, useEffect, useState } from "react";
import { clearBrowserInitData, getBrowserInitData } from "@/lib/browser-auth-session";
import { getInitDataFallback, initTelegram, type TelegramWebApp } from "@/lib/telegram";
import { RoxyLoadingVideo } from "./roxy-loading-video";


async function validateInitData(initData: string): Promise<boolean> {
  try {
    const response = await fetch("/api/v1/me", {
      method: "GET",
      cache: "no-store",
      headers: { "X-Telegram-Init-Data": initData },
    });
    return response.ok;
  } catch {
    return false;
  }
}

function installBrowserInitDataFacade(browserInitData: string): () => void {
  if (typeof window === "undefined") return () => undefined;
  const namespace = window.Telegram;
  const current = namespace?.WebApp;
  if (!namespace || !current) return () => undefined;

  const facade = new Proxy(current, {
    get(target, property) {
      if (property === "initData") return browserInitData;
      const value = Reflect.get(target, property, target);
      return typeof value === "function" ? value.bind(target) : value;
    },
  }) as TelegramWebApp;

  try {
    namespace.WebApp = facade;
  } catch {
    return () => undefined;
  }

  return () => {
    try {
      if (namespace.WebApp === facade) namespace.WebApp = current;
    } catch {
      // Browser auth remains server-validated even if the SDK namespace is immutable.
    }
  };
}

const BROWSER_RESUME_KEY = "__roxy_browser_resume_v1";

function CanonicalLoginRedirect() {
  useEffect(() => {
    const current = new URL(window.location.href);
    let login = "/login?resume=1";
    try {
      // Keep the intended app route in this tab, never copy Telegram launch
      // credentials or private repeat tokens into the public login URL.
      const params = new URLSearchParams();
      for (const name of ["route", "id", "token", "generation", "action", "action_context_id", "create_media", "startapp", "start_payload", "ref", "onboarding", "start", "tgWebAppStartParam", "model", "model_id", "media", "tab", "source", "surface", "scenario", "mode", "workflow", "provider"]) {
        const value = current.searchParams.get(name);
        if (value && value.length <= 512) params.set(name, value);
      }
      // Legacy browser links may use a hash; only product routing fields
      // survive, never tgWebAppData or any signed credential.
      const hash = new URLSearchParams(current.hash.replace(/^#/, ""));
      for (const name of ["startapp", "start_payload", "start", "ref", "tgWebAppStartParam"]) {
        const value = hash.get(name);
        if (!params.has(name) && value && value.length <= 512) params.set(name, value);
      }
      const query = params.toString();
      window.sessionStorage.setItem(BROWSER_RESUME_KEY, current.pathname + (query ? "?" + query : ""));
    } catch {
      // A shared trend's public ID can survive sign-in without tab storage.
      const id = current.searchParams.get("id") || "";
      if (current.pathname === "/mini-app/trend/" && /^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(id)) {
        const params = new URLSearchParams({ trend: id });
        const ref = current.searchParams.get("ref") || "";
        if (/^refw_[0-9a-f]{32}$/.test(ref)) params.set("ref", ref);
        login = "/login?" + params;
      }
    }
    window.location.replace(login);
  }, []);
  return <RoxyLoadingVideo message="Открываю безопасный вход…" />;
}

export function TelegramAuthBoundary({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);

  useEffect(() => {
    let active = true;
    const tg = initTelegram();
    tg?.ready?.();
    tg?.expand?.();

    const run = async () => {
      const nativeInitData = getInitDataFallback();
      if (nativeInitData && nativeInitData !== getBrowserInitData()) {
        // Native Telegram already enters the existing signed WebApp auth contour.
        // Do not add an eager /me probe here: it would become the first app API
        // request and bypass the shared launch/start-param headers used by routing.
        if (active) {
          setAuthenticated(true);
          setReady(true);
        }
        return;
      }

      // The canonical cookie-backed web account takes precedence over a legacy
      // browser Telegram credential saved in sessionStorage. Otherwise an old
      // credential could silently open a different wallet after email/Yandex login.
      try {
        const response = await fetch("/api/v1/web-auth/me", {
          credentials: "same-origin", cache: "no-store",
        });
        if (!response.ok && response.status !== 404) throw new Error("Web session unavailable");
        const payload = response.status === 404 ? null : await response.json();
        if (!active) return;
        const webValid = payload?.authenticated === true;
        window.__ROXY_WEB_SESSION_AUTHENTICATED__ = webValid;
        if (webValid) {
          clearBrowserInitData();
          setAuthenticated(true);
          setReady(true);
          return;
        }
      } catch {
        // Do not fall back to a different stored identity when session state is unknown.
        if (active) setReady(true);
        return;
      }

      const browserInitData = getBrowserInitData();
      if (!browserInitData) {
        if (active) setReady(true);
        return;
      }

      // Telegram.WebApp.initData is read-only in the real SDK. Keep the SDK object
      // untouched and expose the server-issued browser credential through a small
      // in-memory facade so existing API clients keep using the same auth contour.
      const restoreFacade = installBrowserInitDataFacade(browserInitData);
      const valid = await validateInitData(browserInitData);
      if (!active) {
        restoreFacade();
        return;
      }

      if (valid) {
        setAuthenticated(true);
      } else {
        // A stale/expired browser session must not admit the user into an app
        // where every API call will fail with 401.
        clearBrowserInitData();
        restoreFacade();
        try {
          const response = await fetch("/api/v1/web-auth/me", {
            credentials: "same-origin", cache: "no-store",
          });
          const payload = response.ok ? await response.json() : null;
          const webValid = payload?.authenticated === true;
          window.__ROXY_WEB_SESSION_AUTHENTICATED__ = webValid;
          setAuthenticated(webValid);
        } catch {
          setAuthenticated(false);
        }
      }
      setReady(true);
    };

    void run();
    return () => { active = false; };
  }, []);

  if (!ready) {
    return <RoxyLoadingVideo message="Открываю ROXY…" />;
  }
  if (!authenticated) return <CanonicalLoginRedirect />;
  return <>{children}</>;
}