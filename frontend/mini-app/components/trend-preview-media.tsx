"use client";

import { useEffect, useRef, useState } from "react";

type Props = {
  className: string;
  mediaType: string | null | undefined;
  url: string;
  thumbnailUrl?: string | null;
  controls?: boolean;
  label?: string;
  onVideoError?: () => void;
};

function retryUrl(url: string, attempt: number): string {
  return attempt ? `${url}${url.includes("?") ? "&" : "?"}retry=${attempt}` : url;
}

export function TrendPreviewMedia({ className, mediaType, url, thumbnailUrl, controls = false, label, onVideoError }: Props) {
  const [thumbnailFailed, setThumbnailFailed] = useState(false);
  const [imageRetry, setImageRetry] = useState(0);
  const [poster, setPoster] = useState<string | null>(null);
  const [visible, setVisible] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const imageRef = useRef<HTMLImageElement>(null);
  const imageKey = JSON.stringify([url, thumbnailUrl]);
  const [activatedImageKey, setActivatedImageKey] = useState<string | null>(null);
  const imageActivated = activatedImageKey === imageKey;
  const retryTimer = useRef<number | null>(null);

  useEffect(() => {
    setThumbnailFailed(false);
    setImageRetry(0);
    setPoster(null);
    return () => {
      if (retryTimer.current !== null) {
        window.clearTimeout(retryTimer.current);
        retryTimer.current = null;
      }
    };
  }, [thumbnailUrl, url]);

  useEffect(() => {
    if (mediaType === "video" || imageActivated) return;
    const image = imageRef.current;
    if (!image) return;
    // Native lazy loading may prefetch far outside the viewport. Keep the
    // URL absent until the same near-viewport margin as video previews.
    if (typeof IntersectionObserver === "undefined") {
      setActivatedImageKey(imageKey);
      return;
    }
    let active = true;
    const observer = new IntersectionObserver(([entry]) => {
      if (!active || !entry?.isIntersecting) return;
      setActivatedImageKey(imageKey);
      observer.disconnect();
    }, { rootMargin: "120px" });
    observer.observe(image);
    return () => { active = false; observer.disconnect(); };
  }, [mediaType, imageKey, imageActivated]);

  useEffect(() => {
    if (mediaType !== "video") return;
    const video = videoRef.current;
    if (!video) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), {
      rootMargin: "120px",
    });
    observer.observe(video);
    return () => observer.disconnect();
  }, [mediaType]);

  useEffect(() => {
    const video = videoRef.current;
    if (mediaType !== "video" || !visible || !video) return;
    // Keep assignment and cleanup together so a previous effect cannot clear
    // a replacement URL. Removing src alone does not release a loaded video.
    video.src = url;
    return () => {
      video.pause();
      video.removeAttribute("src");
      video.load();
    };
  }, [mediaType, url, visible]);

  useEffect(() => {
    if (mediaType !== "video" || !visible || !thumbnailUrl || poster) return;
    let cancelled = false;
    let timer: number | null = null;
    const load = (attempt: number) => {
      const image = new Image();
      image.onload = () => { if (!cancelled) setPoster(thumbnailUrl); };
      image.onerror = () => {
        if (!cancelled && attempt < 6) timer = window.setTimeout(() => load(attempt + 1), 1000);
      };
      image.src = retryUrl(thumbnailUrl, attempt);
    };
    load(0);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [mediaType, visible, thumbnailUrl, poster]);

  if (mediaType === "video") {
    return <video
      ref={videoRef}
      className={className}
      aria-label={label}
      poster={poster || undefined}
      controls={controls}
      muted
      autoPlay
      loop
      playsInline
      preload="none"
      onError={onVideoError}
    />;
  }

  return <img
    ref={imageRef}
    className={className}
    src={imageActivated ? (thumbnailUrl && !thumbnailFailed ? retryUrl(thumbnailUrl, imageRetry) : url) : undefined}
    alt=""
    loading="lazy"
    decoding="async"
    onError={() => {
      if (!imageActivated || !thumbnailUrl || thumbnailFailed || retryTimer.current !== null) return;
      if (imageRetry >= 3) {
        setThumbnailFailed(true);
      } else {
        retryTimer.current = window.setTimeout(() => {
          retryTimer.current = null;
          setImageRetry((current) => current + 1);
        }, 600);
      }
    }}
  />;
}
