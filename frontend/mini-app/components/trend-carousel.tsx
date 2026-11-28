"use client";

import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { Icon } from "./icons";

type Props = {
  className: string;
  label: string;
  children: ReactNode;
  trackRef?: RefObject<HTMLDivElement | null>;
};

// Include both scroll boundaries even when the last card cannot align with
// the leading edge. Account for the track's snap inset, not just card width.
function snapPositions(node: HTMLDivElement): number[] {
  const max = Math.max(0, node.scrollWidth - node.clientWidth);
  const inset = parseFloat(getComputedStyle(node).scrollPaddingLeft) || 0;
  const left = node.getBoundingClientRect().left + node.clientLeft;
  return [0, ...Array.from(node.children, child => {
    const position = child.getBoundingClientRect().left - left + node.scrollLeft - inset;
    return Math.max(0, Math.min(max, position));
  }), max].sort((a, b) => a - b);
}

export function TrendCarousel({ className, label, children, trackRef }: Props) {
  const localRef = useRef<HTMLDivElement>(null);
  const track = trackRef ?? localRef;
  const id = useId();
  const [edges, setEdges] = useState({ overflow: false, previous: false, next: false });

  useEffect(() => {
    const node = track.current;
    if (!node) return;
    const sync = () => {
      const max = Math.max(0, node.scrollWidth - node.clientWidth);
      const next = { overflow: max > 1, previous: node.scrollLeft > 1, next: node.scrollLeft < max - 1 };
      setEdges(current => current.overflow === next.overflow && current.previous === next.previous && current.next === next.next ? current : next);
    };
    sync();
    node.addEventListener("scroll", sync, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(sync);
    observer?.observe(node);
    Array.from(node.children).forEach(child => observer?.observe(child));
    window.addEventListener("resize", sync);
    return () => {
      node.removeEventListener("scroll", sync);
      observer?.disconnect();
      window.removeEventListener("resize", sync);
    };
  }, [track, children]);

  const advance = (direction: -1 | 1) => {
    const node = track.current;
    if (!node) return;
    const positions = snapPositions(node);
    const current = node.scrollLeft;
    const target = direction === 1
      ? positions.find(position => position > current + 1) ?? positions[positions.length - 1]
      : positions.slice().reverse().find(position => position < current - 1) ?? 0;
    node.scrollTo({
      left: target,
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
  };

  return <div className="trend-carousel">
    <div ref={track} id={id} className={className + " trend-carousel-track"} role="region" aria-label={label} tabIndex={0}
      onKeyDown={event => {
        if (event.target !== event.currentTarget || (event.key !== "ArrowLeft" && event.key !== "ArrowRight")) return;
        event.preventDefault();
        advance(event.key === "ArrowLeft" ? -1 : 1);
      }}>
      {children}
    </div>
    {edges.overflow ? <>
      <button className="trend-carousel-arrow prev" type="button" aria-label="Предыдущие карточки" aria-controls={id} disabled={!edges.previous} onClick={() => advance(-1)}><Icon name="chevron" style={{ transform: "rotate(180deg)" }} /></button>
      <button className="trend-carousel-arrow next" type="button" aria-label="Следующие карточки" aria-controls={id} disabled={!edges.next} onClick={() => advance(1)}><Icon name="chevron" /></button>
    </> : null}
  </div>;
}
