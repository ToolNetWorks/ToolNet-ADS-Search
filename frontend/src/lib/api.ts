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

const TOKEN_STORAGE_KEY = "toolnet_customer_tokens_v1";

export interface StoredTokens {
  accessToken: string;
  refreshToken: string;
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function getStoredTokens(): StoredTokens | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(TOKEN_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredTokens>;
    if (parsed.accessToken && parsed.refreshToken) {
      return { accessToken: parsed.accessToken, refreshToken: parsed.refreshToken };
    }
    return null;
  } catch {
    return null;
  }
}

export function setStoredTokens(tokens: StoredTokens | null): void {
  if (typeof window === "undefined") return;
  if (tokens === null) {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    return;
  }
  window.localStorage.setItem(TOKEN_STORAGE_KEY, JSON.stringify(tokens));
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
    `Không thể xử lý yêu cầu (HTTP ${res.status}).`,
  );
}

let refreshPromise: Promise<StoredTokens | null> | null = null;

async function refreshSessionTokens(): Promise<StoredTokens | null> {
  const current = getStoredTokens();
  if (!current) return null;
  if (refreshPromise) return refreshPromise;

  refreshPromise = (async () => {
    try {
      const res = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: current.refreshToken }),
      });
      if (!res.ok) {
        setStoredTokens(null);
        return null;
      }
      const data = (await res.json()) as AuthResponse;
      const updated: StoredTokens = {
        accessToken: data.tokens.access_token,
        refreshToken: data.tokens.refresh_token,
      };
      setStoredTokens(updated);
      return updated;
    } catch {
      setStoredTokens(null);
      return null;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit & { auth?: boolean } = {},
): Promise<T> {
  const { auth = true, headers, ...init } = options;
  const reqHeaders = new Headers(headers);

  if (!(init.body instanceof FormData) && !reqHeaders.has("Content-Type")) {
    reqHeaders.set("Content-Type", "application/json");
  }

  let tokens = auth ? getStoredTokens() : null;
  if (auth && tokens) {
    reqHeaders.set("Authorization", `Bearer ${tokens.accessToken}`);
  }

  let res = await fetch(`${API_BASE}${path}`, { ...init, headers: reqHeaders });
  if (res.status === 401 && auth && tokens) {
    const refreshed = await refreshSessionTokens();
    if (refreshed) {
      tokens = refreshed;
      reqHeaders.set("Authorization", `Bearer ${tokens.accessToken}`);
      res = await fetch(`${API_BASE}${path}`, { ...init, headers: reqHeaders });
    }
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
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

  searchAds: (query: LocalSearchQueryInput) =>
    apiRequest<LocalFirstSearchResponse>("/search/ads", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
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
      body: JSON.stringify({ library_id: libraryId, platform, source }),
    }),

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
