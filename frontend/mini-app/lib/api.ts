import { getBrowserInitData } from "./browser-auth-session";
import { getInitDataFallback, initTelegram, isWebSessionAuthenticated, telegramHeaders } from "./telegram";
import { rememberGenerationIds } from "./generation-delivery";
import { fetchWithTimeout, uploadTimeoutForFile, userSafeHttpError } from "./http-errors";
import type {
  ActivePromo,
  FeedCard,
  FeedComment,
  FeedSurface,
  Generation,
  GenerationModel,
  GenerationModelFamily,
  Me,
  PartnerStats,
  PromptToolCatalogItem,
  PromptToolTask,
  PublicationScope,
  Quote,
  RecreateGenerationPayload,
  ReferralInvitation,
  ReferralReward,
  TrendItem,
  TrendShare,
  TrendWorkflowQuote,
  TrendWorkflowRun,
} from "./types";

declare global {
  interface Window {
    __roxyPublishPrivacy?: { hidePrompt?: boolean };
  }
}

async function request<T>(path: string, init: RequestInit = {}, timeoutMs?: number): Promise<T> {
  const isForm = typeof FormData !== "undefined" && init.body instanceof FormData;
  const response = await fetchWithTimeout(path, {
    ...init,
    credentials: "same-origin",
    cache: "no-store",
    headers: {
      ...telegramHeaders(Boolean(init.body) && !isForm),
      ...(init.headers || {}),
    },
  }, timeoutMs);
  if (response.status === 204) return undefined as T;
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const error = userSafeHttpError(response.status, payload) as Error & { status?: number };
    error.status = response.status;
    // Stable machine-readable business reason, no provider details exposed.
    const trendFailureCode = response.headers.get("X-Trend-Failure-Code");
    if (trendFailureCode && /^\w{1,64}$/.test(trendFailureCode)) {
      (error as Error & { failureCode?: string }).failureCode = trendFailureCode;
    }
    throw error;
  }
  return payload as T;
}

const ME_RETRY_DELAYS_MS = [0, 180, 650, 1600] as const;
let meRequest: Promise<Me> | null = null;

async function currentUser(): Promise<Me> {
  // All Mini App islands need the same identity during startup. In Telegram's
  // iOS WebView several of them can mount at once, while WebApp.initData is
  // still being hydrated. Share one request instead of racing independent /me
  // calls, and retry transient startup failures after re-priming Telegram.
  if (meRequest) return meRequest;

  const task = (async () => {
    let lastError: unknown = new Error("Не удалось загрузить профиль");
    for (const delay of ME_RETRY_DELAYS_MS) {
      if (delay) await new Promise<void>((resolve) => window.setTimeout(resolve, delay));
      initTelegram();
      try {
        return await request<Me>("/api/v1/me");
      } catch (error) {
        lastError = error;
      }
    }
    throw lastError;
  })();

  meRequest = task;
  try {
    return await task;
  } finally {
    if (meRequest === task) meRequest = null;
  }
}

type PublishOptions = {
  scope: Exclude<PublicationScope, "private">;
  promptVisible?: boolean;
  referencesVisible?: boolean;
};

type PromptBuilderBody = {
  text?: string;
  image_url?: string | null;
  purpose?: "general" | "image" | "video" | "seedance";
  duration_seconds?: 5 | 10 | 15 | null;
};

type VideoPromptBody = {
  video_url: string;
  instruction?: string;
  duration_seconds?: 5 | 10 | 15 | null;
};

export type FeedRemixDraft = {
  source_generation_id: string;
  source_feed_gen_id: string;
  surface: FeedSurface;
  model_id: string;
  effective_model_id: string;
  model_title: string;
  prompt_max_length?: number;
  prompt: string;
  prompt_hidden: boolean;
  prompt_editable: boolean;
  settings: Record<string, unknown>;
  aspect_ratio_options?: string[];
  aspect_ratio_required?: boolean;
  default_aspect_ratio?: string | null;
  resolution_options?: string[];
  resolution_options_with_references?: string[];
  default_resolution?: string | null;
  billing_seconds?: number | null;
  reference_requirements: {
    image_count: number;
    video_count: number;
    audio_count: number;
    required: boolean;
  };
  source_has_video_reference?: boolean | null;
  preview_url?: string | null;
  media?: Array<Record<string, unknown>>;
};

export type FeedRemixComposition = {
  surface: FeedSurface;
  prompt?: string | null;
  reference_ids: string[];
  confirm_own_references: boolean;
  aspect_ratio?: string | null;
  resolution?: string | null;
};

export type FeedRemixQuote = {
  model_id: string;
  cost_rox: string;
  retail_cost_rox: string;
  unit_price_rox: string;
  billing_seconds?: number | null;
  admin_free: boolean;
};

const publicPrivacyDefaults = { prompt_visible: false, references_visible: false };

function normalizePublishOptions(options: Exclude<PublicationScope, "private"> | PublishOptions): PublishOptions {
  return typeof options === "string" ? { scope: options } : options;
}

function promptVisibleForPublish(normalized: PublishOptions): boolean {
  if (typeof window !== "undefined" && window.__roxyPublishPrivacy) {
    return !Boolean(window.__roxyPublishPrivacy.hidePrompt);
  }
  return Boolean(normalized.promptVisible);
}

function normalizeCustomerQuote(quote: Quote): Quote {
  // Generation quote responses carry both the public retail price and the
  // account-specific charge. Customer UI must always treat `cost_rox` as the
  // amount that will actually be debited; the retail amount remains available
  // separately as `retail_cost_rox` for disclosure/analytics.
  if (quote.effective_cost_rox == null) return quote;
  return { ...quote, cost_rox: quote.effective_cost_rox };
}

function idempotencyKey(prefix: string): string {
  if (typeof crypto !== "undefined" && crypto.randomUUID) return `${prefix}:${crypto.randomUUID()}`;
  return `${prefix}:${Date.now()}:${Math.random().toString(16).slice(2)}`;
}

function beginFeedRemix(id: string, surface: FeedSurface): Promise<never> {
  if (typeof window === "undefined") throw new Error("Повтор доступен только в приложении ROXY");
  const target = `/mini-app/remix/?source=${encodeURIComponent(id)}&surface=${encodeURIComponent(surface)}`;
  window.location.assign(target);
  return new Promise<never>(() => undefined);
}

async function trackGenerationStart<T extends { id: string; ids?: string[] }>(promise: Promise<T>): Promise<T> {
  const result = await promise;
  rememberGenerationIds(result.ids?.length ? result.ids : [result.id]);
  return result;
}

export const api = {
  me: currentUser,
  overview: () => request<Record<string, any>>("/api/v1/me/overview"),
  onboarding: () => request<Record<string, any>>("/api/v1/onboarding"),
  completeOnboarding: () => request<Record<string, any>>("/api/v1/onboarding/complete", { method: "POST" }),
  models: () => request<{ models: GenerationModel[]; families?: GenerationModelFamily[]; max_generation_quantity?: number }>("/api/v1/generations/models"),
  generations: (params = "limit=24") => request<{ items: Generation[]; has_more: boolean; next_before?: string | null }>(`/api/v1/generations?${params}`),
  generation: (id: string) => request<Generation>(`/api/v1/generations/${encodeURIComponent(id)}`),
  recreateGeneration: (id: string) => request<RecreateGenerationPayload>(`/api/v1/generations/${encodeURIComponent(id)}/recreate`),
  quote: async (body: Record<string, unknown>) => normalizeCustomerQuote(await request<Quote>("/api/v1/generations/quote", { method: "POST", body: JSON.stringify(body) })),
  create: (body: Record<string, unknown>) => trackGenerationStart(request<{ id: string; ids?: string[]; quantity?: number; status?: string; cost_rox?: string }>("/api/v1/generations", { method: "POST", body: JSON.stringify(body) })),
  upload: (file: File, purpose?: "template-audio" | "template-video" | "template-image") => {
    const form = new FormData();
    form.append("file", file, file.name);
    return request<{
      url: string;
      name?: string;
      mime_type?: string;
      size?: number;
      probe_status?: string | null;
      duration_ms?: number | null;
      reference?: { id: string; kind: "image" | "video" | "audio"; url?: string; source_url?: string; filename?: string | null };
    }>(purpose ? `/api/v1/uploads/${purpose}` : "/api/v1/uploads/kie", { method: "POST", body: form }, uploadTimeoutForFile(file));
  },
  feed: (sort = "recent", offset = 0) => request<{ items: FeedCard[]; has_more?: boolean }>(`/api/v1/feed?sort=${encodeURIComponent(sort)}&limit=24&offset=${offset}`),
  feedItem: (id: string, surface: FeedSurface = "feed") => request<FeedCard>(`/api/v1/feed/${encodeURIComponent(id)}?surface=${encodeURIComponent(surface)}`),
  profileFeed: (referralCode: string, offset = 0) => request<{ author?: Record<string, unknown>; items: FeedCard[] }>(`/api/v1/profiles/${encodeURIComponent(referralCode)}/feed?limit=24&offset=${offset}`),
  publish: (
    id: string,
    options: Exclude<PublicationScope, "private"> | PublishOptions,
  ) => {
    const normalized = normalizePublishOptions(options);
    return request<{ publication_scope: PublicationScope; downgraded_to_profile: boolean; item: FeedCard }>(`/api/v1/feed/${encodeURIComponent(id)}/publish`, {
      method: "POST",
      body: JSON.stringify({
        ...publicPrivacyDefaults,
        publication_scope: normalized.scope,
        prompt_visible: promptVisibleForPublish(normalized),
        references_visible: Boolean(normalized.referencesVisible),
      }),
    });
  },
  removePublication: (id: string, targetScope: "private" | "profile" = "private") => request<{ id: string; publication_scope: PublicationScope; is_public_feed: boolean; is_profile_visible: boolean }>(`/api/v1/feed/${encodeURIComponent(id)}/remove`, {
    method: "POST",
    body: JSON.stringify({ target_scope: targetScope }),
  }),
  like: (id: string, surface: FeedSurface = "feed") => request<{ id: string; surface: FeedSurface; liked_by_me: boolean; likes_count: number }>(`/api/v1/feed/${encodeURIComponent(id)}/like`, {
    method: "POST",
    body: JSON.stringify({ surface }),
  }),
  unlike: (id: string, surface: FeedSurface = "feed") => request<{ id: string; surface: FeedSurface; liked_by_me: boolean; likes_count: number }>(`/api/v1/feed/${encodeURIComponent(id)}/like?surface=${encodeURIComponent(surface)}`, { method: "DELETE" }),
  share: (id: string, surface: FeedSurface = "feed") => request<{ id: string; shares_count: number; link: string | null }>(`/api/v1/feed/${encodeURIComponent(id)}/share`, {
    method: "POST",
    body: JSON.stringify({ surface }),
  }),
  comments: (id: string, surface: FeedSurface = "feed") => request<{ items: FeedComment[] }>(`/api/v1/feed/${encodeURIComponent(id)}/comments?surface=${encodeURIComponent(surface)}&limit=50`),
  addComment: (id: string, surface: FeedSurface, text: string) => request<FeedComment>(`/api/v1/feed/${encodeURIComponent(id)}/comments`, {
    method: "POST",
    body: JSON.stringify({ surface, text }),
  }),
  remix: (id: string, surface: FeedSurface = "feed") => beginFeedRemix(id, surface),
  prepareRemix: (id: string, surface: FeedSurface = "feed") => request<FeedRemixDraft>(`/api/v1/feed/${encodeURIComponent(id)}/remix/prepare?surface=${encodeURIComponent(surface)}`),
  quoteRemix: (id: string, body: FeedRemixComposition) => request<FeedRemixQuote>(`/api/v1/feed/${encodeURIComponent(id)}/remix/quote`, {
    method: "POST",
    body: JSON.stringify(body),
  }),
  launchRemix: (id: string, body: FeedRemixComposition) => trackGenerationStart(request<{ id: string; status: string; source_feed_gen_id: string; parent_generation_id: string; action_type: string; cost_rox: string }>(`/api/v1/feed/${encodeURIComponent(id)}/remix/launch`, {
    method: "POST",
    body: JSON.stringify(body),
  })),
  trends: (mediaType?: "image" | "video") => request<{ items: TrendItem[] }>(`/api/v1/trends?limit=60${mediaType ? `&media_type=${mediaType}` : ""}`),
  trend: (id: string) => request<TrendItem>(`/api/v1/trends/${encodeURIComponent(id)}`),
  latestTrendWorkflow: async (id: string): Promise<TrendWorkflowRun | null> => {
    try {
      return await request<TrendWorkflowRun>(`/api/v1/trends/${encodeURIComponent(id)}/workflow`);
    } catch (error) {
      if ([404, 405].includes(Number((error as { status?: number }).status))) return null;
      throw error;
    }
  },
  trendWorkflow: (runId: string) => request<TrendWorkflowRun>(`/api/v1/trends/workflows/${encodeURIComponent(runId)}`),
  createTrendWorkflow: (id: string, commandKey: string) => request<TrendWorkflowRun>(`/api/v1/trends/${encodeURIComponent(id)}/workflow`, {
    method: "POST",
    headers: { "Idempotency-Key": commandKey },
    body: JSON.stringify({}),
  }),
  quoteTrendWorkflowStep: (runId: string, stepId: string, body: Record<string, unknown>) => request<TrendWorkflowQuote>(`/api/v1/trends/workflows/${encodeURIComponent(runId)}/steps/${encodeURIComponent(stepId)}/quote`, {
    method: "POST",
    body: JSON.stringify(body),
  }),
  runTrendWorkflowStep: (runId: string, stepId: string, commandKey: string, body: Record<string, unknown>) => request<TrendWorkflowRun>(`/api/v1/trends/workflows/${encodeURIComponent(runId)}/steps/${encodeURIComponent(stepId)}/run`, {
    method: "POST",
    headers: { "Idempotency-Key": commandKey },
    body: JSON.stringify(body),
  }),
  shareTrend: (id: string) => {
    const browserCredential = getBrowserInitData();
    const web = isWebSessionAuthenticated() || Boolean(browserCredential && getInitDataFallback() === browserCredential);
    return request<TrendShare>(`/api/v1/trends/${encodeURIComponent(id)}/share${web ? "?web=true" : ""}`, { method: "POST" });
  },
  quoteTrend: (id: string, body: Record<string, unknown>) => request<{ cost_rox: string; retail_cost_rox: string; admin_free: boolean }>(`/api/v1/trends/${encodeURIComponent(id)}/quote`, {
    method: "POST",
    body: JSON.stringify(body),
  }),
  runTrend: (id: string, referenceUrls: string[] = [], userValues: Record<string, string> = {}, options: { resolution?: string; aspectRatio?: string; videoReferenceUrls?: string[]; referenceInputs?: import("./types").TrendReferenceInput[]; quotedCostRox?: string } = {}) => trackGenerationStart(request<{ id: string; task_id?: string; status: string; cost_rox?: string; result_url?: string | null }>(`/api/v1/trends/${encodeURIComponent(id)}/run`, {
    method: "POST",
    body: JSON.stringify({
      reference_urls: referenceUrls,
      ...(options.referenceInputs !== undefined ? { reference_inputs: options.referenceInputs } : {}),
      ...(options.videoReferenceUrls?.length ? { video_reference_urls: options.videoReferenceUrls } : {}),
      ...(Object.keys(userValues).length ? { user_values: userValues } : {}),
      ...(options.resolution ? { resolution: options.resolution } : {}),
      ...(options.aspectRatio ? { aspect_ratio: options.aspectRatio } : {}),
      ...(options.quotedCostRox !== undefined ? { quoted_cost_rox: options.quotedCostRox } : {}),
    }),
  })),
  promptTools: () => request<{ admin_free: boolean; items: PromptToolCatalogItem[] }>("/api/v1/prompt-tools"),
  promptToolTask: (id: string) => request<PromptToolTask>(`/api/v1/prompt-tools/${encodeURIComponent(id)}`),
  buildPrompt: (body: PromptBuilderBody) => request<PromptToolTask>("/api/v1/prompt-tools/prompt-builder", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey("prompt-builder") },
    body: JSON.stringify(body),
  }),
  analyzeImagePrompt: (imageUrl: string, instruction = "") => request<PromptToolTask>("/api/v1/prompt-tools/image-analysis", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey("image-analysis") },
    body: JSON.stringify({ image_url: imageUrl, instruction }),
  }),
  buildVideoPrompt: (body: VideoPromptBody) => request<PromptToolTask>("/api/v1/prompt-tools/video-prompt", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey("video-prompt") },
    body: JSON.stringify(body),
  }),
  activePromo: () => request<ActivePromo>("/api/v1/promocodes/active"),
  referralStats: () => request<PartnerStats>("/api/v1/referrals/stats"),
  referralInvitations: () => request<{ items: ReferralInvitation[] }>("/api/v1/referrals/invitations?limit=20"),
  referralRewards: () => request<{ items: ReferralReward[] }>("/api/v1/referrals/rewards?limit=20"),
  referralTransfers: () => request<{ items: Array<{ id: string; amount_rub: string; rox_amount: string; created_at: string }> }>("/api/v1/referrals/wallet-transfers?limit=20"),
  creatorPartnership: () => request<Record<string, any>>("/api/v1/creator-partnership"),
  applyCreatorPartnership: (body: Record<string, unknown>) => request<Record<string, any>>("/api/v1/creator-partnership/applications", {
    method: "POST",
    headers: { "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(body),
  }),
  transactions: () => request<Array<{ id: string; kind: string; amount: string; balance_after: string; status: string; created_at: string }>>("/api/v1/me/transactions"),
  paymentPackages: () => request<{
    provider: string;
    label: string;
    configured?: boolean;
    currencies: string[];
    packages: Record<string, { credits: string; bonus_credits?: string; total_credits?: string; prices: Record<string, string> }>;
  }>("/api/v1/payments/yookassa/packages"),
  payments: () => request<{ items: Array<{ id: string; status: string; provider: string; amount: string; currency: string; rox: string; payment_url: string; created_at: string }> }>("/api/v1/payments?limit=20"),
  createPayment: (packageId: string) => request<{ id: string; status: string; payment_url: string }>("/api/v1/payments", {
    method: "POST",
    headers: { "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({ provider: "yookassa", package_id: packageId }),
  }),
};
