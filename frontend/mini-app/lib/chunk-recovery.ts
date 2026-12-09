/**
 * Recover transient Next.js chunk-load failures without creating reload loops.
 * A full navigation is necessary for a missing JS module: React reset() alone
 * can reuse the old module manifest and fail the same lazy import again.
 */
const RELOAD_KEY = "roxy.chunk-recovery.last-reload";
const RELOAD_WINDOW_MS = 5 * 60 * 1000;
const RELEASE_PATH = "/mini-app/release.json";
const RELEASE_SHA = /^[a-f0-9]{40}$/;
const NEXT_CHUNK_PATH = /^\/mini-app\/_next\/static\/chunks\/[a-zA-Z0-9._~-]+\.js$/;

function isMiniAppChunkFailure(error: { name?: string; message?: string } | null): boolean {
  if (!isChunkLoadFailure(error)) return false;
  const origin = globalThis.location?.origin;
  const links = (error?.message || "").match(/https?:\/\/[^\s"'()]+|\/[^\s"'()]+/g) || [];
  return links.some((link) => {
    if (NEXT_CHUNK_PATH.test(link)) return true;
    if (!origin || !/^https?:\/\//.test(link)) return false;
    try {
      const url = new URL(link);
      return url.origin === origin && NEXT_CHUNK_PATH.test(url.pathname);
    } catch {
      return false;
    }
  });
}

type StorageLike = Pick<Storage, "getItem" | "setItem">;

export function isChunkLoadFailure(error: { name?: string; message?: string } | null): boolean {
  const description = String(error?.name || "") + " " + String(error?.message || "");
  return /ChunkLoadError|Failed to load chunk|Loading chunk .* failed|Failed to fetch dynamically imported module/i.test(description);
}

function recentReload(lastRaw: string | null, now: number): boolean {
  if (lastRaw === null) return false;
  const previous = Number(lastRaw);
  return Number.isFinite(previous) && now - previous >= 0 && now - previous < RELOAD_WINDOW_MS;
}

export function attemptChunkReload(
  error: { name?: string; message?: string } | null,
  storage: StorageLike | null,
  reload: () => void,
  now: number = Date.now(),
): boolean {
  if (!isChunkLoadFailure(error) || !storage) return false;
  try {
    if (recentReload(storage.getItem(RELOAD_KEY), now)) return false;
    // Record the attempt before reload so a missing deployment does not loop.
    storage.setItem(RELOAD_KEY, String(now));
  } catch {
    // If sessionStorage is blocked, leave recovery to the explicit user action.
    return false;
  }
  reload();
  return true;
}

/** Freshness is required for automatic reload; explicit user refresh still works if offline. */
export async function attemptVerifiedChunkReload(
  error: { name?: string; message?: string } | null,
  build: string,
  storage: StorageLike | null,
  reload: () => void,
  request: typeof fetch = fetch,
  now: () => number = Date.now,
): Promise<boolean> {
  if (!isMiniAppChunkFailure(error) || !RELEASE_SHA.test(build) || !storage) return false;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 2500);
  try {
    if (recentReload(storage.getItem(RELOAD_KEY), now())) return false;
    const response = await request(RELEASE_PATH, {
      cache: "no-store", credentials: "same-origin", redirect: "error", signal: controller.signal,
    });
    if (!response.ok) return false;
    const marker: { sha?: unknown } | null = await response.json();
    if (typeof marker?.sha !== "string" || !RELEASE_SHA.test(marker.sha) || marker.sha === build) return false;
    return attemptChunkReload(error, storage, reload, now());
  } catch {
    return false;
  } finally {
    clearTimeout(timeout);
  }
}

// This runs from static HTML before any Next chunk is required. Only trusted
// constants are interpolated; the parser reads the escaped release data attribute.
export const earlyChunkRecoveryScript = String.raw`
(() => {
  const build = document.currentScript?.dataset.releaseSha || "";
  const pattern = ${RELEASE_SHA.toString()};
  if (!pattern.test(build)) return;

  const key = ${JSON.stringify(RELOAD_KEY)};
  const fence = ${RELOAD_WINDOW_MS};
  const recentlyReloaded = () => {
    const raw = sessionStorage.getItem(key);
    if (raw === null) return false;
    const previous = Number(raw);
    const age = Date.now() - previous;
    return Number.isFinite(previous) && age >= 0 && age < fence;
  };
  let checked = false;

  addEventListener("error", async (event) => {
    if (checked || !(event.target instanceof HTMLScriptElement) || !event.target.src) return;
    const url = new URL(event.target.src, location.href);
    if (url.origin !== location.origin ||
        !${NEXT_CHUNK_PATH.toString()}.test(url.pathname)) return;
    checked = true;

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 2500);
    try {
      if (recentlyReloaded()) return;
      const response = await fetch(${JSON.stringify(RELEASE_PATH)}, {
        cache: "no-store", credentials: "same-origin", redirect: "error", signal: controller.signal,
      });
      if (!response.ok) return;
      const marker = await response.json();
      if (typeof marker?.sha !== "string" || !pattern.test(marker.sha) || marker.sha === build) return;
      if (recentlyReloaded()) return;
      sessionStorage.setItem(key, String(Date.now()));
      location.reload();
    } catch {
      // No automatic reload when offline or access to the release fence is denied.
    } finally {
      clearTimeout(timeout);
    }
  }, true);
})();
`;
