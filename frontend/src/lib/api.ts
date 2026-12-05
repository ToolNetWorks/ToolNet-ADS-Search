import type {
  AdDownloadCapabilities,
  AdvertisementHistory,
  ApiErrorPayload,
  AuthResponse,
  BenchmarkCalibrationResult,
  BenchmarkSuggestionResponse,
  BudgetPlanResult,
  CampaignDraft,
  CampaignPlan,
  CheckoutOrderResponse,
  DeliveryAssumptions,
  DiscoveryFeedResponse,
  DomainAnalysisResult,
  FanpageAnalysisResult,
  FavoriteCollectionSummary,
  FavoritesPage,
  HydratedFavoriteItem,
  LibraryResponse,
  LocalFirstSearchResponse,
  LocalSearchAd,
  LocalSearchQueryInput,
  MediaDownloadResolution,
  OwnedCampaignObservationInput,
  PredictivePerformance,
  RelatedAdsPage,
  SearchHistoryPage,
  SessionSummary,
  SubscriptionPlanSummary,
  TenantSubscriptionSummary,
  WinningProductPage,
  WorkspaceUsageSummary,
} from "@/types/api";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://localhost:8000/api/v1";

const CSRF_ENDPOINT = "/auth/csrf";
const CSRF_HEADER = "X-CSRF-Token";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS", "TRACE"]);

export const API_TIMEOUTS = {
  standard: 30_000,
  enrichment: 120_000,
} as const;

export type ApiErrorKind = "http" | "network" | "timeout" | "csrf" | "session";

export const SESSION_INVALID_EVENT = "toolnet:session-invalid";

export interface SessionInvalidDetail {
  code: string;
  message: string;
}

function removeLegacyTokenStorage(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem("toolnet_customer_tokens_v1");
    window.sessionStorage.removeItem("toolnet_customer_tokens_v1");
  } catch {
    // Browser storage may be unavailable; the app never reads token values from it.
  }
}

removeLegacyTokenStorage();

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly kind: ApiErrorKind;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId?: string,
    kind: ApiErrorKind = "http",
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.kind = kind;
  }
}

export function isSessionInvalidError(error: unknown): error is ApiClientError {
  return error instanceof ApiClientError && error.kind === "session";
}

function toApiClientError(error: unknown): ApiClientError {
  if (error instanceof ApiClientError) return error;
  if (error instanceof DOMException && error.name === "AbortError") {
    return new ApiClientError(0, "REQUEST_ABORTED", "Yêu cầu đã bị hủy.", undefined, "network");
  }
  return new ApiClientError(
    0,
    "NETWORK_ERROR",
    "Không thể kết nối tới máy chủ. Vui lòng kiểm tra mạng và thử lại.",
    undefined,
    "network",
  );
}

async function fetchWithTimeout(
  input: RequestInfo | URL,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController();
  const externalSignal = init.signal;
  let timedOut = false;

  const abortFromCaller = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) controller.abort();
    else externalSignal.addEventListener("abort", abortFromCaller, { once: true });
  }

  const timeoutId = setTimeout(
    () => {
      timedOut = true;
      controller.abort();
    },
    Math.max(timeoutMs, 1),
  );

  try {
    return await fetch(input, { ...init, signal: controller.signal });
  } catch (error) {
    if (timedOut) {
      throw new ApiClientError(
        0,
        "REQUEST_TIMEOUT",
        `Yêu cầu vượt quá ${Math.round(timeoutMs / 1000)} giây.`,
        undefined,
        "timeout",
      );
    }
    if (externalSignal?.aborted) {
      throw new ApiClientError(0, "REQUEST_ABORTED", "Yêu cầu đã bị hủy.", undefined, "network");
    }
    throw toApiClientError(error);
  } finally {
    clearTimeout(timeoutId);
    externalSignal?.removeEventListener("abort", abortFromCaller);
  }
}

let csrfTokenCache: string | null = null;
let csrfTokenPromise: Promise<string> | null = null;

export function clearCsrfToken(): void {
  csrfTokenCache = null;
}

async function fetchCsrfToken(): Promise<string> {
  const res = await fetchWithTimeout(
    `${API_BASE}${CSRF_ENDPOINT}`,
    {
      method: "GET",
      credentials: "include",
      cache: "no-store",
    },
    API_TIMEOUTS.standard,
  );

  if (!res.ok) {
    const error = await parseErrorResponse(res);
    throw new ApiClientError(
      error.status,
      error.code,
      error.message,
      error.requestId,
      error.status === 403 ? "csrf" : "http",
    );
  }

  const data = (await res.json()) as { csrf_token?: string } | null;
  if (!data?.csrf_token) {
    throw new ApiClientError(
      500,
      "CSRF_TOKEN_MISSING",
      "Máy chủ không cấp được mã bảo vệ yêu cầu.",
      undefined,
      "csrf",
    );
  }
  csrfTokenCache = data.csrf_token;
  return csrfTokenCache;
}

function getCsrfToken(): Promise<string> {
  if (csrfTokenCache) return Promise.resolve(csrfTokenCache);
  if (csrfTokenPromise) return csrfTokenPromise;

  const pending = fetchCsrfToken();
  csrfTokenPromise = pending;
  const clearPending = () => {
    if (csrfTokenPromise === pending) csrfTokenPromise = null;
  };
  void pending.then(clearPending, clearPending);
  return pending;
}

async function parseErrorResponse(res: Response): Promise<ApiClientError> {
  try {
    const data = (await res.json()) as Partial<ApiErrorPayload>;
    if (data?.error?.code) {
      return new ApiClientError(
        res.status,
        data.error.code,
        data.error.message ?? "Yêu cầu thất bại.",
        data.error.request_id,
      );
    }
  } catch {
    // Non-JSON upstream/proxy response
  }
  return new ApiClientError(
    res.status,
    `HTTP_${res.status}`,
    "Không thể xử lý yêu cầu lúc này.",
  );
}

interface RefreshResult {
  ok: boolean;
  error?: ApiClientError;
}

let refreshPromise: Promise<RefreshResult> | null = null;
let sessionInvalidNotified = false;

function notifySessionInvalid(error: ApiClientError): void {
  if (typeof window === "undefined" || sessionInvalidNotified) return;
  sessionInvalidNotified = true;
  window.dispatchEvent(
    new CustomEvent<SessionInvalidDetail>(SESSION_INVALID_EVENT, {
      detail: { code: error.code, message: error.message },
    }),
  );
}

async function requestRefresh(): Promise<RefreshResult> {
  try {
    const csrfToken = await getCsrfToken();
    const res = await fetchWithTimeout(
      `${API_BASE}/auth/refresh`,
      {
        method: "POST",
        credentials: "include",
        headers: { [CSRF_HEADER]: csrfToken },
      },
      API_TIMEOUTS.standard,
    );

    if (res.ok) {
      sessionInvalidNotified = false;
      return { ok: true };
    }

    const parsed = await parseErrorResponse(res);
    const kind: ApiErrorKind = parsed.code.startsWith("CSRF_")
      ? "csrf"
      : res.status === 401
        ? "session"
        : "http";
    return {
      ok: false,
      error: new ApiClientError(
        parsed.status,
        parsed.code,
        parsed.message,
        parsed.requestId,
        kind,
      ),
    };
  } catch (error) {
    return { ok: false, error: toApiClientError(error) };
  }
}

function refreshSession(): Promise<RefreshResult> {
  if (refreshPromise) return refreshPromise;

  const pending = (async (): Promise<RefreshResult> => {
    let result = await requestRefresh();
    if (!result.ok && result.error?.kind === "csrf") {
      // A stale cached token must not be reported as an expired session.
      clearCsrfToken();
      result = await requestRefresh();
    }
    return result;
  })();

  refreshPromise = pending;
  const clearPending = () => {
    if (refreshPromise === pending) refreshPromise = null;
  };
  void pending.then(clearPending, clearPending);
  return pending;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit & { auth?: boolean; timeoutMs?: number } = {},
): Promise<T> {
  const { auth = true, headers, timeoutMs = API_TIMEOUTS.standard, ...init } = options;
  const reqHeaders = new Headers(headers);

  if (!(init.body instanceof FormData) && !reqHeaders.has("Content-Type")) {
    reqHeaders.set("Content-Type", "application/json");
  }

  const method = (init.method ?? "GET").toUpperCase();
  if (!SAFE_METHODS.has(method)) {
    const csrfToken = await getCsrfToken();
    reqHeaders.set(CSRF_HEADER, csrfToken);
  }

  const requestInit: RequestInit = {
    ...init,
    headers: reqHeaders,
    credentials: "include",
  };
  const perform = () => fetchWithTimeout(`${API_BASE}${path}`, requestInit, timeoutMs);

  let res = await perform();
  if (res.status === 401 && auth) {
    const refreshed = await refreshSession();
    if (!refreshed.ok) {
      const refreshError =
        refreshed.error ??
        new ApiClientError(
          401,
          "SESSION_REVOKED",
          "Phiên đăng nhập đã hết hạn hoặc bị thu hồi.",
          undefined,
          "session",
        );
      if (refreshError.kind === "session") notifySessionInvalid(refreshError);
      throw refreshError;
    }

    res = await perform();
    if (res.status === 401) {
      const retryError = await parseErrorResponse(res);
      const sessionError = new ApiClientError(
        401,
        retryError.code,
        retryError.message,
        retryError.requestId,
        "session",
      );
      notifySessionInvalid(sessionError);
      throw sessionError;
    }
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  sessionInvalidNotified = false;
  return (await res.json()) as T;
}

export const customerApi = {
  register: (payload: {
    email: string;
    password: string;
    full_name: string;
    workspace_name?: string;
  }) =>
    apiRequest<AuthResponse>("/auth/register", {
      method: "POST",
      auth: false,
      body: JSON.stringify(payload),
    }),

  login: (payload: { email: string; password: string }) =>
    apiRequest<AuthResponse>("/auth/login", {
      method: "POST",
      auth: false,
      body: JSON.stringify(payload),
    }),

  logout: (revokeAll = false) =>
    apiRequest<{ revoked_sessions: number }>("/auth/logout", {
      method: "POST",
      auth: false,
      body: JSON.stringify({ revoke_all: revokeAll }),
    }),

  getProfile: () =>
    apiRequest<{ user: AuthResponse["user"]; tenant: AuthResponse["tenant"] }>(
      "/users/me",
    ),

  updateProfile: (full_name: string) =>
    apiRequest<AuthResponse["user"]>("/users/me", {
      method: "PATCH",
      body: JSON.stringify({ full_name }),
    }),

  listSessions: () => apiRequest<SessionSummary[]>("/users/me/sessions"),

  revokeSession: (sessionId: string) =>
    apiRequest<{ revoked: boolean }>(`/users/me/sessions/${sessionId}`, {
      method: "DELETE",
    }),

  exportPersonalData: () =>
    apiRequest<Record<string, unknown>>("/users/me/personal-data"),

  listPublicPlans: () =>
    apiRequest<SubscriptionPlanSummary[]>("/subscriptions/plans", { auth: false }),

  getMySubscription: () =>
    apiRequest<TenantSubscriptionSummary | null>("/subscriptions/me"),

  getMyUsage: () => apiRequest<WorkspaceUsageSummary>("/subscriptions/usage"),

  getPaymentStatus: () =>
    apiRequest<{ enabled: boolean; status: string }>("/subscriptions/payment-status", { auth: false }),

  createCheckout: (plan_code: string) =>
    apiRequest<CheckoutOrderResponse>("/subscriptions/checkout", {
      method: "POST",
      body: JSON.stringify({ plan_code }),
    }),

  searchLocal: (query: LocalSearchQueryInput, idempotencyKey?: string) =>
    apiRequest<LocalFirstSearchResponse>("/search/local", {
      method: "POST",
      headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
      body: JSON.stringify(query),
    }),

  searchAds: (query: LocalSearchQueryInput, submissionKey: string = crypto.randomUUID()) =>
    apiRequest<LocalFirstSearchResponse>("/search/ads", {
      method: "POST",
      headers: { "Idempotency-Key": submissionKey },
      body: JSON.stringify(query),
    }),

  browseLibrary: (payload: Record<string, unknown>) =>
    apiRequest<LibraryResponse>("/discovery/library", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getDiscoveryFeed: (payload: Record<string, unknown>) =>
    apiRequest<DiscoveryFeedResponse>("/discovery/feed", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  searchImage: (file: File, country = "VN") => {
    const form = new FormData();
    form.append("file", file);
    form.append("country", country);
    return apiRequest<{
      recognition: {
        recognition: { product_name: string | null; product_category: string | null };
        keywords: { primary_keyword: string | null };
      };
      local_search: LocalFirstSearchResponse | null;
    }>("/search/image", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: form,
    });
  },

  searchVideoFile: (file: File, country = "VN") => {
    const form = new FormData();
    form.append("file", file);
    form.append("country", country);
    return apiRequest<{
      recognition: {
        recognition: { product_name: string | null };
        keywords: { primary_keyword: string | null };
      };
      local_search: LocalFirstSearchResponse | null;
    }>("/search/video", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: form,
    });
  },

  searchVideoUrl: (url: string, country = "VN") =>
    apiRequest<{
      url_recognition: { recognition: { product_name: string | null } };
      search_items: LocalSearchAd[];
    }>("/search/url", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ url, country }),
    }),

  getAdDetail: (libraryId: string, platform = "meta") =>
    apiRequest<LocalSearchAd>(
      `/search/ads/detail?platform=${encodeURIComponent(platform)}&library_id=${encodeURIComponent(libraryId)}`,
    ),

  enrichAdDetail: (
    libraryId: string,
    platform = "meta",
    source: "auto" | "details" | "page" = "auto",
  ) =>
    apiRequest<import("@/types/api").AdDetailEnrichmentResponse>("/search/ads/detail/enrich", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ library_id: libraryId, platform, source, cache_only: false }),
      timeoutMs: API_TIMEOUTS.enrichment,
    }),

  calculateDeliveryScenario: (libraryId: string, platform: string, parameters: DeliveryAssumptions) =>
    apiRequest<PredictivePerformance>(
      `/analytics/ads/${encodeURIComponent(libraryId)}/delivery-scenario?platform=${encodeURIComponent(platform)}`,
      { method: "POST", body: JSON.stringify(parameters) },
    ),

  getAdHistory: (advertisementId: string, window = "30d") =>
    apiRequest<AdvertisementHistory>(
      `/analytics/ads/${advertisementId}/history?window=${window}`,
    ),

  getRelatedAds: (payload: {
    by: "fanpage" | "domain" | "creative_group";
    page_id?: string | null;
    domain?: string | null;
    creative_group_id?: string | null;
    exclude_advertisement_id?: string | null;
  }) =>
    apiRequest<RelatedAdsPage>("/analytics/related", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  discoverWinningProducts: (query: LocalSearchQueryInput) =>
    apiRequest<WinningProductPage>("/discovery/winning-products", {
      method: "POST",
      body: JSON.stringify(query),
    }),

  analyzeDomain: (domain_or_url: string, scope: "registrable" | "hostname" = "registrable") =>
    apiRequest<DomainAnalysisResult>("/analytics/domains/analyze", {
      method: "POST",
      body: JSON.stringify({ domain_or_url, scope }),
    }),

  analyzeFanpage: (query: string, platform = "meta") =>
    apiRequest<FanpageAnalysisResult>("/analytics/fanpages/analyze", {
      method: "POST",
      body: JSON.stringify({ query, platform }),
    }),

  inspectAdDownloads: (libraryId: string, platform = "meta") =>
    apiRequest<AdDownloadCapabilities>("/media/ads/inspect", {
      method: "POST",
      body: JSON.stringify({ library_id: libraryId, platform }),
    }),

  resolveAdDownload: (payload: {
    platform: string;
    library_id: string;
    request: {
      source_surface: "ad_card" | "ad_detail" | "favorites" | "search_result";
      delivery_method: "DIRECT_CDN_DOWNLOAD" | "HTTP_302_REDIRECT";
      asset_kind: "best" | "video" | "image" | "thumbnail";
      creative_index?: number;
      include_thumbnail_fallback?: boolean;
    };
  }) =>
    apiRequest<MediaDownloadResolution>("/media/ads/resolve", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  reportDownloadComplete: (requestId: string) =>
    apiRequest<{ recorded: boolean }>(`/media/ads/${requestId}/complete`, {
      method: "POST",
    }),

  listHistory: (params = "") =>
    apiRequest<SearchHistoryPage>(`/history${params ? `?${params}` : ""}`),

  recordHistory: (payload: Record<string, unknown>) =>
    apiRequest<unknown>("/history", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  rerunHistory: (historyId: string) =>
    apiRequest<{
      search_source?: string;
      response?: LocalFirstSearchResponse | { data?: { items?: LocalSearchAd[] } };
      local_search?: LocalFirstSearchResponse;
    }>(`/history/${historyId}/rerun`, { method: "POST" }),

  deleteHistory: (historyId: string) =>
    apiRequest<{ deleted: boolean }>(`/history/${historyId}`, { method: "DELETE" }),

  clearHistory: () =>
    apiRequest<{ deleted_count: number }>("/history", { method: "DELETE" }),

  listCollections: () =>
    apiRequest<{ items: FavoriteCollectionSummary[] }>("/favorites/collections"),

  createCollection: (name: string, kind = "custom") =>
    apiRequest<FavoriteCollectionSummary>("/favorites/collections", {
      method: "POST",
      body: JSON.stringify({ name, kind }),
    }),

  listFavorites: (query: Record<string, unknown> = {}) =>
    apiRequest<FavoritesPage>("/favorites/search", {
      method: "POST",
      body: JSON.stringify(query),
    }),

  saveFavorite: (payload: {
    platform: string;
    library_id: string;
    advertisement_id?: string | null;
    note?: string | null;
  }) =>
    apiRequest<{ created: boolean; favorite: HydratedFavoriteItem["favorite"] }>(
      "/favorites",
      { method: "POST", body: JSON.stringify(payload) },
    ),

  removeFavorite: (favoriteId: string) =>
    apiRequest<{ deleted: boolean }>(`/favorites/${favoriteId}`, { method: "DELETE" }),

  updateFavoriteNote: (favoriteId: string, note: string | null) =>
    apiRequest<HydratedFavoriteItem>(`/favorites/${favoriteId}/note`, {
      method: "PATCH",
      body: JSON.stringify({ note }),
    }),

  listCampaignDrafts: () => apiRequest<CampaignDraft[]>("/campaigns/drafts"),

  getCampaignDraft: (draftId: string) =>
    apiRequest<CampaignDraft>(`/campaigns/drafts/${draftId}`),

  planBudget: (payload: Record<string, unknown>) =>
    apiRequest<BudgetPlanResult>("/campaigns/plan/budget", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  suggestBenchmarks: (payload: {
    country_code?: string | null;
    geographic_scope?: string | null;
    platform?: string;
    publisher_platform?: string | null;
    industry?: string | null;
    objective?: "reach" | "traffic" | "messages";
    currency?: string;
    creative_format?: "image" | "video" | "carousel" | "mixed";
  }) =>
    apiRequest<BenchmarkSuggestionResponse>("/campaigns/benchmarks/suggest", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  calibrateBenchmarks: (payload: {
    currency: string;
    observations: OwnedCampaignObservationInput[];
    reported_unique_reach?: number | null;
    reach_scope_consistent?: boolean;
    country?: string | null;
    industry?: string | null;
    publisher_platform?: string | null;
    objective?: "reach" | "traffic" | "messages" | null;
    ownership_confirmed?: boolean;
  }) =>
    apiRequest<BenchmarkCalibrationResult>("/campaigns/benchmarks/calibrate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  buildPlanFromProduct: (payload: {
    product_input: Record<string, unknown>;
    plan_input: Record<string, unknown>;
  }) =>
    apiRequest<CampaignPlan>("/campaigns/plan/from-product", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  buildPlanFromAd: (payload: {
    platform: string;
    library_id: string;
    advertisement_id?: string | null;
    plan_input: Record<string, unknown>;
  }) =>
    apiRequest<CampaignPlan>("/campaigns/plan/from-ad", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  createCampaignDraft: (plan: CampaignPlan) =>
    apiRequest<CampaignDraft>("/campaigns/drafts", {
      method: "POST",
      body: JSON.stringify({ plan, status: "draft" }),
    }),

  updateCampaignDraft: (
    draftId: string,
    expectedVersion: number,
    update: Record<string, unknown>,
  ) =>
    apiRequest<CampaignDraft>(`/campaigns/drafts/${draftId}`, {
      method: "PATCH",
      body: JSON.stringify({ expected_version: expectedVersion, update }),
    }),

  duplicateCampaignDraft: (draftId: string, newPlanName?: string) =>
    apiRequest<CampaignDraft>(`/campaigns/drafts/${draftId}/duplicate`, {
      method: "POST",
      body: JSON.stringify({ new_plan_name: newPlanName || null }),
    }),

  reproduceCampaignDraft: (draftId: string) =>
    apiRequest<CampaignDraft>(`/campaigns/drafts/${draftId}/reproduce`, {
      method: "POST",
    }),

  deleteCampaignDraft: (draftId: string) =>
    apiRequest<{ deleted: boolean }>(`/campaigns/drafts/${draftId}`, {
      method: "DELETE",
    }),

  exportCampaignDraft: (draftId: string, format: "json" | "csv") =>
    apiRequest<{ filename: string; content_type: string; content: string }>(
      `/campaigns/drafts/${draftId}/export?format=${format}`,
    ),
};
