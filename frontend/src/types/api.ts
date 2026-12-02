export type MetaPlatformId =
  | "facebook"
  | "instagram"
  | "whatsapp"
  | "messenger"
  | "threads"
  | "audience_network";

export type MessageDestinationApp =
  | "whatsapp"
  | "messenger"
  | "instagram_direct"
  | "other";

export type LocalAdStatus = "active" | "inactive" | "paused" | "unknown";
export type LocalActiveStatusFilter = "all" | LocalAdStatus;
export type LocalSortField =
  | "relevance"
  | "start_date"
  | "running_days"
  | "first_seen_at"
  | "last_seen_at"
  | "duplicate_count"
  | "similar_creative_count"
  | "burst_index"
  | "scaling_score"
  | "estimated_spend"
  | "estimated_reach";
export type LocalSortDirection = "asc" | "desc";
export type DiscoveryTab = "all" | "new_5d" | "ready_to_scale" | "weekly_breakout";

export interface ApiErrorPayload {
  error: {
    code: string;
    message: string;
    request_id?: string;
    retryable?: boolean;
  };
}

export interface AdMedia {
  type: "image" | "video";
  url: string;
  thumbnail_url?: string | null;
}

export interface MetricRange {
  lower: number | null;
  upper: number | null;
}

export interface ScenarioValues {
  low: string | number;
  base: string | number;
  high: string | number;
}

export interface AnalyticsMetric {
  value: string | number | null;
  lower_bound: string | number | null;
  upper_bound: string | number | null;
  scenarios: ScenarioValues | null;
  status: "AVAILABLE" | "INSUFFICIENT_DATA" | "STALE_DATA";
  classification:
    | "SOURCE_REPORTED"
    | "SOURCE_ESTIMATED"
    | "TOOLNET_ESTIMATED"
    | "SIMULATED_BUDGET"
    | null;
  reason_codes: string[];
  unit: string;
  currency: string | null;
  evidence_references: string[];
  methodology: string | null;
  expires_at: string | null;
}

export interface AdAnalytics {
  contract_version: string;
  comparison_context?: { currency?: string | null } | null;
  estimated_metrics: {
    estimated_total_spend: AnalyticsMetric;
    estimated_daily_spend: AnalyticsMetric;
    estimated_impressions: AnalyticsMetric;
    estimated_reach: AnalyticsMetric;
    estimated_frequency: AnalyticsMetric;
  };
  cost_metrics: {
    estimated_cpm: AnalyticsMetric;
    estimated_cost_per_reach: AnalyticsMetric;
    estimated_cost_per_1000_reach: AnalyticsMetric;
    estimated_cpc: AnalyticsMetric;
    estimated_cost_per_conversation: AnalyticsMetric;
  };
  performance_metrics: {
    estimated_ctr: AnalyticsMetric;
    estimated_clicks: AnalyticsMetric;
    estimated_conversations: AnalyticsMetric;
    estimated_conversation_rate: AnalyticsMetric;
  };
  budget_projection: {
    projected_budget: AnalyticsMetric;
    disclaimer: string;
  };
  burst_index: AnalyticsMetric;
  scaling_score: AnalyticsMetric;
  duplicate_statistics: {
    duplicate_count: number | null;
    similar_creative_count: number | null;
    classification: string | null;
    status: "AVAILABLE" | "INSUFFICIENT_DATA";
    scope_note: string;
  };
  data_quality: "AVAILABLE" | "PARTIAL" | "INSUFFICIENT_DATA";
  evidence: string[];
  calculation_methodology: string[];
  limitations: string[];
}

export interface LocalSearchAd {
  advertisement_id?: string | null;
  provider: string;
  platform: string;
  library_id: string;
  page_id?: string | null;
  page_name?: string | null;
  page_url?: string | null;
  title?: string | null;
  body?: string | null;
  description?: string | null;
  cta_text?: string | null;
  message_destination_app?: MessageDestinationApp | null;
  messaging_destinations?: MessageDestinationApp[];
  landing_url?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  is_active?: boolean | null;
  status: LocalAdStatus;
  publisher_platforms: string[];
  media: AdMedia[];
  impressions?: MetricRange | null;
  analytics: AdAnalytics;
  country_code?: string | null;
  language?: string | null;
  category?: string | null;
  verified_domains: string[];
  first_seen_at: string;
  last_seen_at: string;
  source_updated_at?: string | null;
  running_days?: number | null;
  running_days_basis?: "start_to_end" | "start_to_last_seen" | null;
  running_days_cutoff?: string | null;
  providers: string[];
  observed_scope?: string | null;
  creative_media_types: string[];
  creative_group_id?: string | null;
  duplicate_count?: number | null;
  similar_creative_count?: number | null;
  duplicate_classification?: string | null;
  estimated_spend_min?: string | number | null;
  estimated_spend_max?: string | number | null;
  estimated_reach_min?: string | number | null;
  estimated_reach_max?: string | number | null;
  burst_index?: number | null;
  scaling_score?: number | null;
  scoring_status?: string | null;
  ready_to_scale_eligible: boolean;
  weekly_breakout_eligible: boolean;
}

export interface LocalSearchFiltersInput {
  country?: string | null;
  language?: string | null;
  publisher_platforms?: string[];
  publisher_platform_match_all?: boolean;
  media_type?: "all" | "image" | "video";
  active_status?: LocalActiveStatusFilter;
  fanpage_name?: string | null;
  domain?: string | null;
  domain_match_mode?: "exact" | "fuzzy";
  start_date_from?: string | null;
  start_date_to?: string | null;
  min_running_days?: number | null;
  duplicate_count_min?: number | null;
  burst_index_min?: number | null;
  scaling_score_min?: number | null;
}

export interface LocalSearchQueryInput {
  keyword?: string | null;
  mode?: "keyword" | "product" | "exact";
  exact_match?: boolean;
  filters?: LocalSearchFiltersInput;
  sort_by?: LocalSortField | null;
  sort_direction?: LocalSortDirection;
  page_size?: number;
  cursor?: string | null;
  discovery_tab?: DiscoveryTab | null;
}

export interface LocalFirstSearchResponse {
  items: LocalSearchAd[];
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
  search_mode: string;
  data_source: "local" | "gateway" | "hybrid";
  freshness_status: string;
  coverage_status: string;
  last_observed_at: string | null;
  freshness: {
    status: string;
    note: string;
    last_observed_at: string | null;
  };
  coverage: {
    status: string;
    scope_description: string;
    disclaimer: string;
  };
}

export interface LibraryResponse {
  tab: DiscoveryTab;
  tab_rule: string;
  search_response: LocalFirstSearchResponse;
  items: LocalSearchAd[];
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
  applied_sort: LocalSortField;
  sort_direction: LocalSortDirection;
  disclaimer: string;
}

export interface UserSummary {
  user_id: string;
  tenant_id: string;
  email: string;
  full_name: string;
  role: "customer" | "admin";
  status: string;
  last_login_at: string | null;
  created_at: string;
}

export interface TenantSummary {
  tenant_id: string;
  name: string;
  slug: string;
  status: string;
  created_at: string;
}

export interface AuthResponse {
  user: UserSummary;
  tenant: TenantSummary;
  tokens: {
    token_type: string;
    access_token: string;
    expires_in_seconds: number;
    refresh_token: string;
  };
  session_id: string;
}

export interface SessionSummary {
  session_id: string;
  user_agent: string | null;
  last_seen_at: string;
  expires_at: string;
  is_current: boolean;
}

export interface SubscriptionPlanSummary {
  plan_id: string;
  plan_code: string;
  display_name: string;
  tier_order: number;
  billing_cycle_days: number;
  price_amount: string | number;
  currency: string;
  is_active: boolean;
  is_public: boolean;
  daily_search_limit: number | null;
  daily_image_recognition_limit: number | null;
  daily_video_recognition_limit: number | null;
  daily_upstream_refresh_limit: number | null;
  daily_media_download_limit: number | null;
  can_use_advanced_filters: boolean;
  can_use_competitor_analytics: boolean;
  can_use_campaign_builder: boolean;
  can_export_campaign_plan: boolean;
  can_download_video: boolean;
  can_download_image: boolean;
  can_download_thumbnail: boolean;
  fair_use_rpm: number;
}

export interface TenantSubscriptionSummary {
  subscription_id: string | null;
  tenant_id: string;
  status: "active" | "expired" | "canceled" | "pending_payment";
  starts_at: string | null;
  expires_at: string | null;
  plan: SubscriptionPlanSummary;
  unlimited_fair_use_note: string;
}

export interface WorkspaceUsageSummary {
  tenant_id: string;
  user_id: string;
  usage_day_utc: string;
  plan_code: string;
  operations: Array<{
    operation_kind: string;
    used_today: number;
    daily_limit: number | null;
    remaining_today: number | null;
  }>;
}

export interface CheckoutOrderResponse {
  transaction_id: string;
  order_code: string;
  plan_code: string;
  amount_expected: string | number;
  currency: string;
  status: string;
  expires_at: string;
  payment_instruction: string;
}

export interface AdDownloadCapabilities {
  provider: string;
  library_id: string;
  has_video_download: boolean;
  has_image_download: boolean;
  has_thumbnail_download: boolean;
  candidates: Array<{
    candidate_index: number;
    asset_kind: "video" | "image" | "thumbnail";
    quality_label: string;
    downloadable: boolean;
    unavailable_reason_code: string | null;
    unavailable_reason: string | null;
    supported_delivery_methods: Array<"DIRECT_CDN_DOWNLOAD" | "HTTP_302_REDIRECT">;
  }>;
  unavailable_reasons: string[];
}

export interface MediaDownloadResolution {
  request_id: string;
  delivery_method: "DIRECT_CDN_DOWNLOAD" | "HTTP_302_REDIRECT";
  target_url: string;
  safe_filename: string;
  asset_kind: "video" | "image" | "thumbnail";
  quota_remaining: number | null;
}

export interface WinningProductItem {
  product_group_id: string;
  product_name: string | null;
  observed_ads: number;
  active_ads: number;
  new_ads_5d: number;
  distinct_fanpages: number;
  related_verified_domains: number;
  burst_index: number | null;
  scaling_score: number | null;
  data_coverage: string;
  disclaimer: string;
  representative_ads: LocalSearchAd[];
  ranking_reasons: Array<{ code: string; detail: string }>;
}

export interface WinningProductPage {
  items: WinningProductItem[];
  returned_count: number;
  coverage_reason: string;
}

export interface DomainAnalysisResult {
  registrable_domain: string;
  observed_hostnames: string[];
  valid_landing_urls: string[];
  total_observed_ads: number;
  active_ads: number;
  stopped_ads: number;
  unknown_status_ads: number;
  new_ads_5d: number;
  creative_group_count: number;
  linked_fanpages: Array<{
    platform: string;
    page_id: string;
    page_name: string | null;
    observed_ads: number;
    active_ads: number;
  }>;
  disclaimer: string;
}

export interface FanpageAnalysisResult {
  platform: string;
  page_id: string;
  page_name: string;
  page_url: string | null;
  total_observed_ads: number;
  active_ads: number;
  stopped_ads: number;
  unknown_status_ads: number;
  new_ads_5d: number;
  creative_group_count: number;
  verified_domains: string[];
  disclaimer: string;
}

export interface AdvertisementHistory {
  advertisement_id: string;
  points: Array<{
    snapshot_date: string;
    observed_at: string;
    status: string;
    impressions_min: number | null;
    impressions_max: number | null;
    creative_count: number | null;
  }>;
  scope_note: string;
}

export interface RelatedAdsPage {
  items: LocalSearchAd[];
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
}

export interface SearchHistoryItem {
  history_id: string;
  search_type: "keyword" | "image" | "video" | "url_reels";
  status: string;
  returned_count: number;
  searched_at: string;
  keyword: string | null;
  publisher_platforms: string[];
  country: string | null;
  mode: string | null;
}

export interface SearchHistoryPage {
  items: SearchHistoryItem[];
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
  api_requests_made: number;
  ai_requests_made: number;
}

export interface FavoritesPage {
  items: HydratedFavoriteItem[];
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
}

export interface FavoriteCollectionSummary {
  collection_id: string;
  name: string;
  kind: string;
  description: string | null;
  item_count?: number;
}

export interface HydratedFavoriteItem {
  favorite: {
    favorite_id: string;
    platform: string;
    library_id: string;
    advertisement_id: string | null;
    collection_ids: string[];
    note: string | null;
    created_at: string;
  };
  ad: LocalSearchAd | null;
  source_unavailable: boolean;
  source_unavailable_reason: string | null;
  download_capabilities: AdDownloadCapabilities | null;
}

export interface CampaignDraft {
  draft_id: string;
  version: number;
  status: "draft" | "ready" | "archived";
  updated_at: string;
  plan: {
    plan_name: string;
    objective: "reach" | "traffic" | "messages";
    geographic_scope: string;
    publisher_platforms: string[];
    currency: string;
    creative_format: string;
    campaign_duration_days: number;
    budget_mode: "results_to_budget" | "budget_to_results";
    target_metric: "reach" | "impressions" | "clicks" | "conversations";
    total_budget: AnalyticsMetric;
    daily_budget: AnalyticsMetric;
    budget_plan: {
      estimated_total_budget: AnalyticsMetric;
      estimated_daily_budget: AnalyticsMetric;
      expected_results: AnalyticsMetric;
      has_user_assumptions: boolean;
      has_verified_benchmarks: boolean;
      assumptions: string[];
      data_limitations: string[];
      daily_budget_disclaimer: string;
    };
    ad_group_templates: Array<{
      group_key: string;
      name: string;
      role: string;
      allocation_percent: string | number;
      allocated_total_budget: AnalyticsMetric;
      allocated_daily_budget: AnalyticsMetric;
      recommended_placements: string[];
    }>;
    disclaimer: string;
  };
}
