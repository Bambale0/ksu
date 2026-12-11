"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { AspectRatioSelect } from "@/components/aspect-ratio-select";
import { isAspectRatioReady, selectedAspectRatio } from "@/lib/aspect-ratio";
import { StandaloneShell } from "@/components/standalone-shell";
import { api, type FeedRemixDraft, type FeedRemixQuote } from "@/lib/api";
import { copyToClipboard, haptic, notify, telegramHeaders } from "@/lib/telegram";
import type { FeedSurface } from "@/lib/types";

type OwnedReference = {
  id: string;
  kind: "image" | "video" | "audio";
  name: string;
  url: string;
};

const EMPTY_REFERENCE_REQUIREMENTS = {
  image_count: 0,
  video_count: 0,
  audio_count: 0,
  required: false,
};

function queryContext(): { source: string; surface: FeedSurface } {
  if (typeof window === "undefined") return { source: "", surface: "feed" };
  const params = new URL(window.location.href).searchParams;
  return {
    source: params.get("source") || "",
    surface: params.get("surface") === "profile" ? "profile" : "feed",
  };
}

function mediaKind(url: string): "image" | "video" | "audio" {
  if (/\.(mp4|mov|webm|m4v)(\?|$)/i.test(url)) return "video";
  if (/\.(mp3|wav|m4a|aac|ogg|flac)(\?|$)/i.test(url)) return "audio";
  return "image";
}

function requirementLabel(kind: OwnedReference["kind"], count: number): string {
  if (kind === "image") return `${count} ${count === 1 ? "своё фото" : "своих фото"}`;
  if (kind === "video") return `${count} ${count === 1 ? "своё видео" : "своих видео"}`;
  return `${count} ${count === 1 ? "свой аудиофайл" : "своих аудиофайла"}`;
}

function returnToFeed(): void {
  if (window.history.length > 1) {
    window.history.back();
    return;
  }
  window.location.assign("/mini-app/");
}

export default function FeedRemixPage() {
  const [draft, setDraft] = useState<FeedRemixDraft | null>(null);
  const [sourceId, setSourceId] = useState("");
  const [surface, setSurface] = useState<FeedSurface>("feed");
  const [prompt, setPrompt] = useState("");
  const [aspectRatio, setAspectRatio] = useState("");
  const [resolution, setResolution] = useState("");
  const [references, setReferences] = useState<OwnedReference[]>([]);
  const [quote, setQuote] = useState<FeedRemixQuote | null>(null);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [copyingLink, setCopyingLink] = useState(false);
  const [error, setError] = useState("");
  const quoteSeq = useRef(0);

  useEffect(() => {
    let active = true;
    const load = async () => {
      const query = queryContext();
      setSourceId(query.source);
      setSurface(query.surface);
      if (!query.source) {
        setError("Не удалось определить работу для повтора");
        setLoading(false);
        return;
      }
      try {
        const prepared = await api.prepareRemix(query.source, query.surface);
        if (!active) return;
        setDraft(prepared);
        setAspectRatio(selectedAspectRatio(prepared));
        const options = prepared.resolution_options || [];
        setResolution(options.includes(prepared.default_resolution || "") ? prepared.default_resolution || "" : options[0] || "");
        setSurface(prepared.surface || query.surface);
        setPrompt(prepared.prompt || "");
        setError("");
      } catch (reason) {
        if (active) setError(reason instanceof Error ? reason.message : "Не удалось подготовить повтор");
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => { active = false; };
  }, []);

  const counts = useMemo(() => ({
    image: references.filter((item) => item.kind === "image").length,
    video: references.filter((item) => item.kind === "video").length,
    audio: references.filter((item) => item.kind === "audio").length,
  }), [references]);

  const referenceRequirements = draft?.reference_requirements ?? EMPTY_REFERENCE_REQUIREMENTS;
  const isSeedanceAuthorReplay = typeof draft?.source_has_video_reference === "boolean";
  const isHappyWan = draft?.effective_model_id === "happywan";
  const sourceHasVideoReference = draft?.source_has_video_reference === true;

  const requirementsMet = useMemo(() => (
    Boolean(draft)
      && (isSeedanceAuthorReplay
        ? counts.image === Number(referenceRequirements.image_count || 0)
          && counts.video === 0
          && counts.audio === 0
        : counts.image >= Number(referenceRequirements.image_count || 0)
          && counts.video >= Number(referenceRequirements.video_count || 0)
          && counts.audio >= Number(referenceRequirements.audio_count || 0))
  ), [counts, draft, isSeedanceAuthorReplay, referenceRequirements]);

  const ratioReady = Boolean(draft && isAspectRatioReady(draft, aspectRatio));
  const availableResolutions = (counts.image > 0 ? draft?.resolution_options_with_references ?? draft?.resolution_options : draft?.resolution_options) || [];
  const selectedResolution = availableResolutions.includes(resolution) ? resolution
    : availableResolutions.includes(draft?.default_resolution || "") ? draft?.default_resolution || "" : availableResolutions[0] || "";

  useEffect(() => {
    const seq = ++quoteSeq.current;
    setQuote(null);
    if (!draft || !sourceId || !requirementsMet || !ratioReady || uploading || launching) {
      setQuote(null);
      return;
    }
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.quoteRemix(sourceId, {
          surface,
          prompt: draft.prompt_editable ? prompt : null,
          reference_ids: references.map((item) => item.id),
          confirm_own_references: true,
          ...(aspectRatio ? { aspect_ratio: aspectRatio } : {}),
          ...(selectedResolution ? { resolution: selectedResolution } : {}),
        });
        if (quoteSeq.current === seq) {
          setQuote(next);
          setError("");
        }
      } catch (reason) {
        if (quoteSeq.current === seq) {
          setQuote(null);
          setError(reason instanceof Error ? reason.message : "Не удалось рассчитать стоимость");
        }
      }
    }, 260);
    return () => { window.clearTimeout(timer); quoteSeq.current += 1; };
  }, [aspectRatio, draft, launching, prompt, ratioReady, references, requirementsMet, selectedResolution, sourceId, surface, uploading]);

  const upload = async (files: File[], expectedKind?: OwnedReference["kind"], maxFiles = 12) => {
    const selectedFiles = files.slice(0, Math.max(0, Math.min(12, maxFiles)));
    if (!selectedFiles.length || uploading) return;
    quoteSeq.current += 1;
    setQuote(null);
    setUploading(true);
    setError("");
    try {
      const added: OwnedReference[] = [];
      for (const file of selectedFiles) {
        const result = await api.upload(file);
        const reference = result.reference;
        if (!reference?.id || !reference.kind) throw new Error("ROXY не сохранила референс. Попробуйте ещё раз.");
        if (expectedKind && reference.kind !== expectedKind) {
          throw new Error(expectedKind === "image" ? "Загрузите изображение" : expectedKind === "video" ? "Загрузите видео" : "Загрузите аудиофайл");
        }
        added.push({
          id: reference.id,
          kind: reference.kind,
          name: result.name || reference.filename || file.name,
          url: result.url,
        });
      }
      setReferences((current) => {
        if (isHappyWan) return [...current, ...added];
        const ids = new Set(current.map((item) => item.id));
        return [...current, ...added.filter((item) => !ids.has(item.id))];
      });
      notify("success");
      haptic("light");
    } catch (reason) {
      notify("error");
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить референс");
    } finally {
      setUploading(false);
    }
  };

  const copyRepeatLink = async () => {
    if (!sourceId || copyingLink) return;
    setCopyingLink(true);
    setError("");
    try {
      const response = await fetch(
        `/api/v1/feed/${encodeURIComponent(sourceId)}/link?kind=remix&surface=${encodeURIComponent(surface)}`,
        {
          credentials: "same-origin",
          cache: "no-store",
          headers: telegramHeaders(false),
        },
      );
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        const detail = payload?.detail ?? payload?.message ?? `HTTP ${response.status}`;
        throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
      }
      const link = String(payload?.link || "").trim();
      if (!link) throw new Error("Ссылка повтора пока недоступна");
      const copied = await copyToClipboard(link);
      if (!copied) throw new Error("Не удалось скопировать ссылку повтора");
      notify("success");
      haptic("light");
    } catch (reason) {
      notify("error");
      setError(reason instanceof Error ? reason.message : "Не удалось скопировать ссылку повтора");
    } finally {
      setCopyingLink(false);
    }
  };

  const launch = async () => {
    if (!draft || !sourceId || !requirementsMet || !ratioReady || !quote || uploading || launching) return;
    setLaunching(true);
    setError("");
    try {
      const created = await api.launchRemix(sourceId, {
        surface,
        prompt: draft.prompt_editable ? prompt : null,
        reference_ids: references.map((item) => item.id),
        confirm_own_references: true,
        ...(aspectRatio ? { aspect_ratio: aspectRatio } : {}),
        ...(selectedResolution ? { resolution: selectedResolution } : {}),
      });
      notify("success");
      haptic("medium");
      window.location.assign(`/mini-app/?route=history&generation=${encodeURIComponent(created.id)}`);
    } catch (reason) {
      notify("error");
      setError(reason instanceof Error ? reason.message : "Не удалось запустить повтор");
      setLaunching(false);
    }
  };

  const requiredRows = ([
    ["image", Number(referenceRequirements.image_count || 0), "image/*"],
    ["video", Number(referenceRequirements.video_count || 0), "video/*"],
    ["audio", Number(referenceRequirements.audio_count || 0), "audio/*"],
  ] as const).filter(([, count]) => count > 0);

  const previewUrl = draft?.preview_url || "";
  const previewKind = mediaKind(previewUrl);

  return (
    <StandaloneShell
      kicker="Повтор из ленты"
      title={draft?.model_title || "Своя версия работы"}
      copy={isSeedanceAuthorReplay
        ? sourceHasVideoReference
          ? "Берём идею и настройки исходной работы. Видео автора задаст движение, а ваши фото — внешность."
          : "Берём идею и настройки исходной работы, а внешность переносим с ваших фото."
        : "Берём идею и настройки исходной работы, а референсы добавляете вы. Файлы автора в вашу генерацию не переносятся."}
    >
      {loading ? <div className="panel tool-panel"><p className="muted">Подготавливаю повтор…</p></div> : null}
      {error ? <div className="action-error" role="alert">{error}</div> : null}

      {draft ? <>
        <div className="panel tool-panel">
          <p className="muted">Повтор запущен не будет автоматически — сначала добавьте свои референсы и подтвердите запуск.</p>
        </div>
        <div className="tool-grid">
          <div className="panel tool-panel">
            {previewUrl && previewKind === "video" ? <video className="trend-preview" src={previewUrl} controls playsInline /> : null}
            {previewUrl && previewKind === "audio" ? <audio src={previewUrl} controls /> : null}
            {previewUrl && previewKind === "image" ? <img className="trend-preview" src={previewUrl} alt="Исходная работа" /> : null}

            <div>
              <span className="kicker">1 · Идея</span>
              {draft.prompt_hidden
                ? <><h2>Промпт автора скрыт</h2><p className="muted">{isSeedanceAuthorReplay ? "ROXY использует исходный промпт на сервере, но не раскрывает его. Добавьте свои фото для переноса внешности." : "ROXY использует исходный промпт на сервере, но не раскрывает его. Вам остаётся заменить референсы своими."}</p></>
                : <label className="field"><span className="label">Описание</span><textarea className="control textarea" value={prompt} onChange={(event) => setPrompt(event.target.value)} maxLength={draft.prompt_max_length || 8000} /></label>}
            </div>

            <div>
              <span className="kicker">2 · Ваши референсы</span>
              <h2>{isSeedanceAuthorReplay ? "Добавьте фото внешности" : requiredRows.length ? "Замените референсы автора" : "Добавьте свои референсы"}</h2>
              <p className="muted">{isSeedanceAuthorReplay
                ? sourceHasVideoReference
                  ? "Исходный видео-референс автора задаст движение и сцену. Ваши фото зададут внешность; ссылка на видео автора останется скрыта."
                  : "У автора нет видео-референса: ROXY повторит его промпт и настройки с вашими фото, не подставляя готовый ролик."
                : "В повтор попадут только файлы из вашего аккаунта ROXY. Авторские референсы для обычных моделей не копируются."}</p>

              {requiredRows.length ? <div className="form-stack">
                {requiredRows.map(([kind, required, accept]) => {
                  const current = counts[kind];
                  return <div className="field" key={kind}>
                    <span className="label">Нужно: {requirementLabel(kind, required)} · добавлено {current}</span>
                    {isSeedanceAuthorReplay && current >= required ? <p className="muted">Нужные фото добавлены. Чтобы заменить фото, удалите его ниже.</p> : <label className="upload-control">
                      <span>{uploading ? "Загружаю…" : current >= required ? "Добавить ещё" : "Выбрать файлы"}</span>
                      <input type="file" multiple accept={accept} disabled={uploading} onChange={(event) => {
                        const files = Array.from(event.currentTarget.files || []);
                        event.currentTarget.value = "";
                        const remaining = Math.max(0, required - current);
                        void upload(files, kind, isSeedanceAuthorReplay ? remaining : 12);
                      }} />
                    </label>}
                  </div>;
                })}
              </div> : <label className="upload-control">
                <span>{uploading ? "Загружаю…" : isSeedanceAuthorReplay ? "Добавить фото" : "Добавить фото, видео или аудио"}</span>
                <input type="file" multiple accept={isSeedanceAuthorReplay ? "image/*" : "image/*,video/*,audio/*"} disabled={uploading} onChange={(event) => {
                  const files = Array.from(event.currentTarget.files || []);
                  event.currentTarget.value = "";
                  void upload(files, isSeedanceAuthorReplay ? "image" : undefined);
                }} />
              </label>}

              {references.length ? <div className="upload-list">
                {references.map((reference, index) => <button type="button" key={`${reference.id}-${index}`} onClick={() => { quoteSeq.current += 1; setQuote(null); setReferences((current) => current.filter((item, position) => isHappyWan ? position !== index : item.id !== reference.id)); }}>{reference.name} ×</button>)}
              </div> : null}

              {!requirementsMet ? <p className="muted">Сначала добавьте все свои референсы, которые нужны для этой работы.</p> : null}
            </div>
          </div>

          <aside className="panel tool-panel">
            <span className="kicker">3 · Запуск</span>
            <h2>{draft.model_title || "Повтор работы"}</h2>
            <p className="muted">{isSeedanceAuthorReplay ? "ROXY восстановит авторский рецепт на сервере и передаст фото как референсы внешности." : "Настройки исходной работы сохранены. ROXY автоматически выберет text/reference режим модели по вашим файлам."}</p>
            <AspectRatioSelect options={draft} value={aspectRatio} disabled={launching} onChange={(value) => { setAspectRatio(value); setQuote(null); }} />
            {Boolean(availableResolutions.length) ? <fieldset className="field" style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
              <legend className="label">Разрешение</legend>
              <div role="radiogroup" aria-label="Разрешение" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(70px, 1fr))", gap: 8 }}>
                {availableResolutions.map(value => <button key={value} type="button" role="radio" aria-checked={selectedResolution === value} disabled={launching} className={selectedResolution === value ? "primary" : "secondary"} onClick={() => {
                  if (selectedResolution === value) return;
                  haptic("light");
                  quoteSeq.current += 1;
                  setResolution(value);
                  setQuote(null);
                }}>{value}</button>)}
              </div>
            </fieldset> : null}
            <div className="quote-box">
              <span>Стоимость</span>
              <strong>{quote?.cost_rox ? `${quote.cost_rox} ROX` : "—"}</strong>
              <small>{quote ? (quote.admin_free ? "Для администратора бесплатно" : "Расчёт готов") : !ratioReady ? "Выберите соотношение сторон" : requirementsMet ? "Считаю…" : "Добавьте референсы"}</small>
            </div>
            <button className="primary wide" type="button" disabled={!quote?.cost_rox || !requirementsMet || !ratioReady || uploading || launching} onClick={() => void launch()}>{launching ? "Запускаю…" : quote?.cost_rox ? `Повторить · ${quote.cost_rox} ROX` : "Повторить"}</button>
            <button className="secondary wide" type="button" disabled={copyingLink || launching} onClick={() => void copyRepeatLink()}>{copyingLink ? "Копирую…" : "Скопировать ссылку повтора"}</button>
            <button className="secondary wide" type="button" disabled={launching} onClick={returnToFeed}>Вернуться в ленту</button>
          </aside>
        </div>
      </> : null}
    </StandaloneShell>
  );
}
