"use client";

import { useEffect, useRef, useState } from "react";

type WinterClip = "snow" | "fir" | "crystal" | "frame1" | "frame2";

/** Cosmetic-only native MP4. No media request until near the visible viewport,
 * no playback in reduced motion or a hidden document; CSS artwork is fallback. */
export function WinterMotion({ clip, className = "" }: { clip: WinterClip; className?: string }) {
  const host = useRef<HTMLSpanElement>(null);
  const [active, setActive] = useState(false);
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false;
    const update = () => {
      const next = visible && !reduced.matches && document.visibilityState === "visible";
      if (!next) setPlaying(false);
      setActive(next);
    };
    const observer = typeof IntersectionObserver === "function"
      ? new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; update(); }, { threshold: 0.1 })
      : null;
    if (observer) observer.observe(node);
    else { visible = true; update(); }
    reduced.addEventListener("change", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      observer?.disconnect();
      reduced.removeEventListener("change", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);
  return <span ref={host} className={`winter-motion ${className}`} aria-hidden="true"
    data-winter-motion={clip} data-playing={active && playing ? "true" : "false"}>
    {active ? <video src={`/mini-app/winter-media/${clip}.mp4?v=20261207-reference300`}
      autoPlay muted loop playsInline preload="none" disablePictureInPicture
      tabIndex={-1} aria-hidden="true" onPlaying={() => setPlaying(true)}
      onPause={() => setPlaying(false)} onError={() => setPlaying(false)} /> : null}
  </span>;
}
