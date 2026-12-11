"use client";

import { TrendCarousel } from "@/components/trend-carousel";

import { createPortal } from "react-dom";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { TrendPreviewMedia } from "@/components/trend-preview-media";
import { haptic } from "@/lib/telegram";
import { TrendCategoryAdmin } from "@/components/trend-category-admin";
import { TrendCollectionAdmin } from "@/components/trend-collection-admin";
import { trendCollectionsApi, type TrendCollection } from "@/lib/trend-collections-api";
import { trendUsageLabel } from "@/lib/trend-usage";
import type { TrendItem } from "@/lib/types";

function catalogScreen(): HTMLElement | null {
  for (const node of Array.from(document.querySelectorAll<HTMLElement>(".main-shell > .screen"))) {
    const kicker = node.querySelector<HTMLElement>(".screen-head .kicker")?.textContent?.trim();
    if (kicker === "Каталог" || node.classList.contains("roxy-catalog-feature-mode")) return node;
  }
  return null;
}

function ensureHost(): HTMLElement | null {
  const catalog = catalogScreen();
  if (!catalog) return null;
  const existing = catalog.querySelector<HTMLElement>(":scope > #roxy-catalog-trend-folders");
  if (existing) return existing;
  const liveTrends = catalog.querySelector<HTMLElement>(":scope > #roxy-live-trends");
  if (!liveTrends) return null;
  const host = document.createElement("div");
  host.id = "roxy-catalog-trend-folders";
  host.dataset.trendFolders = "catalog";
  liveTrends.insertAdjacentElement("afterend", host);
  return host;
}

function countLabel(count: number): string {
  if (count === 1) return "1 шаблон";
  if (count > 1 && count < 5) return `${count} шаблона`;
  return `${count} шаблонов`;
}

function price(trend: TrendItem): string {
  if (trend.cost_is_estimate && !trend.admin_free) return "По длительности видео";
  if (trend.admin_free || trend.cost_rox === "0.00" || trend.cost_rox === "0") return "Бесплатно";
  if (!trend.cost_rox) return "—";
  const value = Number(trend.cost_rox);
  return Number.isFinite(value)
    ? `${value.toLocaleString("ru-RU", { maximumFractionDigits: 2 })} ROX`
    : `${trend.cost_rox} ROX`;
}

function CollectionRail({ folder, open }: { folder: TrendCollection; open: () => void }) {
  const node = useRef<HTMLElement>(null);
  const [items, setItems] = useState<TrendItem[]>([]);
  useEffect(() => {
    if (!node.current) return;
    let active = true;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      observer.disconnect();
      void trendCollectionsApi.items(folder.id).then(result => {
        if (active) setItems((result.items || []).slice(0, 8));
      }).catch(() => { /* The full collection remains accessible. */ });
    });
    observer.observe(node.current);
    return () => { active = false; observer.disconnect(); };
  }, [folder.id]);
  return <section className="template-rail" ref={node} aria-label={folder.title}>
    <header><h3>{folder.title}</h3><button className="home-trend-folders-back" type="button" onClick={open} aria-label={`Все шаблоны: ${folder.title}`}>Все</button></header>
    {items.length ? <TrendCarousel className="template-rail-track" label={`Шаблоны категории ${folder.title}`}>{items.map(trend => (
      <a key={trend.id} className="template-rail-card winter-trend-frame" href={`/mini-app/trend/?id=${encodeURIComponent(trend.id)}`}>
        {trend.preview_url ? <TrendPreviewMedia className="home-trend-folder-media winter-trend-media" mediaType={trend.media_type} url={trend.preview_url} thumbnailUrl={trend.preview_thumbnail_url} /> : null}
        {trend.media_type === "video" ? <span className="template-rail-video">Видео</span> : null}
        <strong>{trend.title}</strong>
      </a>
    ))}</TrendCarousel> : null}
  </section>;
}

export function CatalogTrendFolders() {
  const [host, setHost] = useState<HTMLElement | null>(null);
  const [collections, setCollections] = useState<TrendCollection[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [showFolders, setShowFolders] = useState(false);
  const [mediaType, setMediaType] = useState<"image" | "video">("image");
  const [items, setItems] = useState<TrendItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const itemRequestVersion = useRef(0);

  useEffect(() => {
    let frame = 0;
    const sync = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setHost(ensureHost()));
    };
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { childList: true, subtree: true });
    return () => { cancelAnimationFrame(frame); observer.disconnect(); };
  }, []);

  const refreshCollections = useCallback(async () => {
    setLoading(true);
    try {
      const response = await trendCollectionsApi.list();
      setCollections((response.items || []).filter((folder) => folder.system_key !== "trends"));
      setError("");
    } catch (cause) {
      setCollections([]);
      setError(cause instanceof Error ? cause.message : "Не удалось загрузить категории");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!host) return;
    void refreshCollections();
  }, [host, refreshCollections]);

  const selected = useMemo(
    () => collections.find((folder) => folder.id === selectedId) || null,
    [collections, selectedId],
  );

  const loadItems = useCallback(async (collectionId: string, kind: "image" | "video") => {
    const version = ++itemRequestVersion.current;
    setLoading(true);
    setError("");
    try {
      const response = await trendCollectionsApi.items(collectionId, kind);
      if (version !== itemRequestVersion.current) return;
      setItems(response.items || []);
    } catch (cause) {
      if (version !== itemRequestVersion.current) return;
      setItems([]);
      setError(cause instanceof Error ? cause.message : "Не удалось загрузить шаблоны");
    } finally {
      if (version === itemRequestVersion.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedId) {
      void loadItems(selectedId, mediaType);
      return;
    }
    itemRequestVersion.current += 1;
    setItems([]);
    setLoading(false);
    setError("");
  }, [selectedId, mediaType, loadItems]);

  if (!host) return null;

  return createPortal(
    <section className={`catalog-trend-folders${selected ? " is-open" : ""}`} aria-label="Категории шаблонов">
      <style>{`
        #roxy-catalog-trend-folders{margin:0 0 24px;min-width:0}
        .catalog-trend-folders{display:grid;gap:13px;margin:2px 0 26px;min-width:0}
        .template-rail{min-width:0;display:grid;gap:10px;margin:8px 0}
        .template-rail header{display:flex;align-items:center;justify-content:space-between;gap:12px}
        .template-rail h3{margin:0;color:#e2b5ff;font-size:20px;overflow-wrap:anywhere}
        .template-rail-track{display:grid;grid-auto-flow:column;grid-auto-columns:clamp(126px,42%,220px);gap:10px;overflow-x:auto;scroll-snap-type:x proximity;padding:3px}
        .template-rail-card{position:relative;isolation:isolate;display:flex;align-items:end;aspect-ratio:3/4;overflow:hidden;border-radius:18px;color:white;text-decoration:none;scroll-snap-align:start;padding:12px}
        .template-rail-card::after{content:"";position:absolute;inset:var(--winter-trend-inset);border-radius:12px;pointer-events:none;z-index:-1;background:linear-gradient(transparent 45%,rgba(8,5,12,.94))}
        .template-rail-card .home-trend-folder-media{z-index:-2}
        .template-rail-card strong{overflow-wrap:anywhere}
        .template-rail-video{position:absolute;top:8px;right:8px;background:#17131d;border-radius:8px;padding:4px 7px;font-size:11px}
        .catalog-trend-folders.is-open{position:fixed;z-index:70;inset:0 0 calc(92px + var(--tg-safe-bottom)) 0;overflow-x:hidden;overflow-y:auto;overscroll-behavior:contain;margin:0;padding:calc(18px + var(--tg-safe-top)) max(14px,var(--tg-safe-right)) 28px max(14px,var(--tg-safe-left));background:#0b0b10;align-content:start;-webkit-overflow-scrolling:touch}
        .catalog-trend-folders .home-trend-folders-head{display:flex;align-items:end;justify-content:space-between;gap:12px}
        .catalog-trend-folders .home-trend-folders-copy{display:grid;gap:4px;min-width:0}
        .catalog-trend-folders .home-trend-folders-copy h2{margin:0;font-size:24px;line-height:1;letter-spacing:-.04em}
        .catalog-trend-folders .home-trend-folders-copy p{margin:2px 0 0;color:var(--muted);font-size:12px;line-height:1.4}
        .catalog-trend-folders .home-trend-folders-actions{display:flex;align-items:center;gap:8px;flex-shrink:0}
        .catalog-trend-folders .home-trend-folders-back{border:1px solid rgba(255,255,255,.11);background:#17131d;color:#fff;border-radius:999px;padding:8px 11px;font-weight:850;flex-shrink:0}
        .catalog-trend-folders .home-trend-folders-admin{display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;min-height:0}
        .catalog-trend-folders .home-trend-folder-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:10px;min-width:0}
        .catalog-trend-folders .home-trend-folder{position:relative;min-height:158px;overflow:hidden;border:1px solid rgba(190,117,255,.24);border-radius:23px;background:radial-gradient(circle at 80% 12%,rgba(170,74,255,.2),transparent 42%),linear-gradient(145deg,#15101e,#09070d);color:#fff;padding:0;text-align:left;box-shadow:0 16px 38px rgba(0,0,0,.2)}
        .catalog-trend-folders .home-trend-folder-preview{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;opacity:.52}
        .catalog-trend-folders .home-trend-folder::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(5,3,9,.06),rgba(5,3,9,.9))}
        .catalog-trend-folders .home-trend-folder-card-copy{position:absolute;z-index:2;inset:auto 13px 13px;display:grid;gap:5px}
        .catalog-trend-folders .home-trend-folder-card-copy strong{font-size:18px;line-height:1.05}
        .catalog-trend-folders .home-trend-folder-card-copy small{color:rgba(255,255,255,.72);font-size:11px;line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
        .catalog-trend-folders .home-trend-folder-meta,.catalog-trend-folders .home-trend-folder-item-meta{display:flex;gap:5px;flex-wrap:wrap}
        .catalog-trend-folders .home-trend-folder-meta span,.catalog-trend-folders .home-trend-folder-item-meta span{padding:5px 7px;border-radius:999px;border:1px solid rgba(225,192,255,.18);background:rgba(12,8,18,.62);color:#ead8f8;font-size:9px;font-weight:850}
        .catalog-trend-folders .home-trend-folder-tabs{display:grid;grid-template-columns:1fr 1fr;gap:7px;padding:4px;border:1px solid rgba(255,255,255,.08);border-radius:17px;background:#0c0a0f}
        .catalog-trend-folders .home-trend-folder-tabs button{min-height:42px;border:0;border-radius:13px;background:transparent;color:#9d95a7;font-weight:850}
        .catalog-trend-folders .home-trend-folder-tabs button.active{background:linear-gradient(135deg,rgba(159,72,255,.88),rgba(207,94,255,.82));color:#fff;box-shadow:0 8px 24px rgba(165,72,255,.18)}
        .catalog-trend-folders .home-trend-folder-items{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;overflow:visible;padding:2px 0 8px;min-width:0}
        .catalog-trend-folders .home-trend-folder-item{--winter-trend-aperture:16px;position:relative;aspect-ratio:3/4;min-height:0;min-width:0;overflow:hidden;border-radius:22px;color:#fff}
        .catalog-trend-folders .home-trend-folder-item-open{position:absolute;inset:0;width:100%;padding:0;border:0;background:transparent;color:inherit;text-align:left}
        .catalog-trend-folders .home-trend-folder-media{background:#0b0910}
        .catalog-trend-folders .home-trend-folder-item-open::after{content:"";position:absolute;inset:var(--winter-trend-inset);border-radius:var(--winter-trend-aperture);background:linear-gradient(180deg,rgba(0,0,0,.04) 28%,rgba(4,3,7,.88) 100%);pointer-events:none}
        .catalog-trend-folders .home-trend-folder-item-copy{position:absolute;z-index:2;left:14px;right:14px;bottom:14px;display:grid;gap:6px}
        .catalog-trend-folders .home-trend-folder-item-copy strong{font-size:18px;line-height:1.05}
        .catalog-trend-folders .home-trend-folder-item-copy small{color:rgba(255,255,255,.72);font-size:11px;line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
        .catalog-trend-folders .home-trend-folders-empty{padding:17px;border:1px dashed rgba(190,130,255,.26);border-radius:20px;color:var(--muted);background:rgba(16,12,22,.72)}
        .catalog-trend-folders .home-trend-folders-error{padding:11px 13px;border-radius:14px;background:rgba(255,80,120,.1);color:#ffc6d3}
        
      `}</style>
      {selected ? <div className="home-trend-folders-head">
        <div className="home-trend-folders-copy">
          <h2>{selected.title}</h2>
          {selected.description ? <p>{selected.description}</p> : null}
        </div>
        <div className="home-trend-folders-actions">
          <button className="home-trend-folders-back" type="button" onClick={() => setSelectedId("")}>← Назад</button>
          <TrendCollectionAdmin onChanged={refreshCollections} />
        </div>
      </div> : <div className="home-trend-folders-admin" aria-label="Управление шаблонами и категориями">
        <TrendCollectionAdmin onChanged={refreshCollections} />
        <TrendCategoryAdmin onChanged={refreshCollections} />
      </div>}
      {error ? <div className="home-trend-folders-error" role="alert">{error}</div> : null}
      {!selected ? loading ? <div className="home-trend-folders-empty">Загружаю категории…</div> : collections.length ? <>
        <button className="primary wide" type="button" aria-expanded={showFolders} onClick={() => setShowFolders(current => !current)}>{showFolders ? "Свернуть список категорий" : "Посмотреть все шаблоны"}</button>
        {!showFolders ? collections.map(folder => <CollectionRail key={folder.id} folder={folder} open={() => {
          setSelectedId(folder.id);
          setMediaType(!folder.photo_count && folder.video_count ? "video" : "image");
        }} />) : <div className="home-trend-folder-grid">
        {collections.map((folder) => <button className="home-trend-folder" type="button" key={folder.id} onClick={() => {
          haptic("light");
          setSelectedId(folder.id);
          setMediaType(Number(folder.photo_count || 0) > 0 || Number(folder.video_count || 0) === 0 ? "image" : "video");
        }}>
          {folder.preview_url ? <TrendPreviewMedia className="home-trend-folder-preview" mediaType={folder.preview_media_type} url={folder.preview_url} thumbnailUrl={folder.preview_thumbnail_url} /> : null}
          <span className="home-trend-folder-card-copy">
            <strong>{folder.title}</strong>
            {folder.description ? <small>{folder.description}</small> : null}
            <span className="home-trend-folder-meta"><span>{countLabel(Number(folder.item_count || 0))}</span><span>Фото {folder.photo_count || 0}</span><span>Видео {folder.video_count || 0}</span></span>
          </span>
        </button>)}
      </div>}</> : <div className="home-trend-folders-empty">Категории скоро появятся здесь.</div> : <>
        <div className="home-trend-folder-tabs" role="tablist" aria-label="Тип шаблона">
          <button className={mediaType === "image" ? "active" : ""} role="tab" aria-selected={mediaType === "image"} type="button" onClick={() => setMediaType("image")}>Фото · {selected.photo_count || 0}</button>
          <button className={mediaType === "video" ? "active" : ""} role="tab" aria-selected={mediaType === "video"} type="button" onClick={() => setMediaType("video")}>Видео · {selected.video_count || 0}</button>
        </div>
        {loading ? <div className="home-trend-folders-empty">Загружаю шаблоны…</div> : items.length ? <div className="home-trend-folder-items">{items.map((trend) => <article className="home-trend-folder-item winter-trend-frame" key={trend.id}>
          <button type="button" className="home-trend-folder-item-open" onClick={() => {
            haptic("light");
            window.location.assign(`/mini-app/trend/?id=${encodeURIComponent(trend.id)}`);
          }}>
            {trend.preview_url ? <TrendPreviewMedia className="home-trend-folder-media winter-trend-media" mediaType={trend.media_type} url={trend.preview_url} thumbnailUrl={trend.preview_thumbnail_url} /> : null}
            <span className="home-trend-folder-item-copy">
              <strong>{trend.title}</strong>
              {trend.description ? <small>{trend.description}</small> : null}
              <span className="home-trend-folder-item-meta"><span>{trendUsageLabel(trend.usage_count)}</span><span>{trend.media_type === "video" ? "Видео" : "Фото"}</span>{trend.workflow_type === "sequential_photo_video" ? <span>2 шага: фото → видео</span> : null}<span>{price(trend)}</span></span>
            </span>
          </button>
        </article>)}</div> : <div className="home-trend-folders-empty">В этой вкладке пока нет шаблонов.</div>}
      </>}
    </section>,
    host,
  );
}
