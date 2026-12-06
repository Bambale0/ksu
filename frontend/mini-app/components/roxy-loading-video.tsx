"use client";

import { useEffect, useRef, useState } from "react";

const MOBILE_MEDIA = "(max-width: 767px) and (orientation: portrait)";
const MINIMUM_SPLASH_MS = 7000;
let bootDeadline: number | undefined;

// The first video owns the clock for this document; auth and app boot share it.
function startupDeadline(): number {
  if (bootDeadline === undefined) {
    // Only the existing isolated E2E build may omit the cosmetic hold.
    const shortTest = process.env.NEXT_PUBLIC_ROXY_E2E === "1"
      && new URLSearchParams(window.location.search).get("__roxy_e2e_splash") !== "1";
    bootDeadline = performance.now() + (shortTest ? 0 : MINIMUM_SPLASH_MS);
  }
  return bootDeadline;
}

export function useMinimumSplashElapsed(): boolean {
  const [elapsed, setElapsed] = useState(false);
  useEffect(() => {
    const remaining = Math.max(0, startupDeadline() - performance.now());
    if (remaining === 0) {
      setElapsed(true);
      return;
    }
    const timer = window.setTimeout(() => setElapsed(true), remaining);
    return () => window.clearTimeout(timer);
  }, []);
  return elapsed;
}

/**
 * Cosmetic boot screen. App readiness is owned by the calling boundary, NOT by
 * playback events; a broken or blocked video can never hold navigation open.
 */
export function RoxyLoadingVideo({ message = "Студия творчества" }: { message?: string }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [fallback, setFallback] = useState(false);

  useEffect(() => {
    startupDeadline();
    const video = videoRef.current;
    if (!video) return;

    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      video.pause();
      setFallback(true);
      return;
    }

    // Safari/Telegram WebView may block autoplay (including low-power mode).
    // Keep the approved winter poster instead of waiting for playback.
    const start = video.play();
    if (start && typeof start.catch === "function") {
      void start.catch(() => setFallback(true));
    }
    return () => video.pause();
  }, []);

  return (
    <div
      className={`splash splash-video${playing && !fallback ? " splash-video-playing" : ""}${fallback ? " splash-video-fallback" : ""}`}
      role="status"
      aria-label="ROXY загружается"
    >
      <picture className="splash-video-poster" aria-hidden="true">
        <source media={MOBILE_MEDIA} srcSet="/mini-app/loading/roxy-winter-poster-mobile-9x16.svg" />
        <img src="/mini-app/loading/roxy-winter-poster-web-16x9.svg" alt="" fetchPriority="high" />
      </picture>
      <video
        ref={videoRef}
        className="splash-video-media"
        autoPlay
        muted
        playsInline
        loop
        preload="auto"
        aria-hidden="true"
        onLoadedData={() => { if (!videoRef.current?.paused) setPlaying(true); }}
        onPlaying={() => setPlaying(true)}
        onError={() => setFallback(true)}
      >
        <source src="/mini-app/loading/roxy-loading-mobile-9x16.mp4?v=winter-2026" type="video/mp4" media={MOBILE_MEDIA} />
        <source src="/mini-app/loading/roxy-loading-mobile-9x16.webm?v=winter-2026" type="video/webm" media={MOBILE_MEDIA} />
        <source src="/mini-app/loading/roxy-loading-web-16x9.webm?v=winter-2026" type="video/webm" />
        <source src="/mini-app/loading/roxy-loading-web-16x9.mp4?v=winter-2026" type="video/mp4" />
      </video>
      <span className="splash-video-accessible">ROXY · {message}</span>
    </div>
  );
}