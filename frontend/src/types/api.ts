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
export type DiscoveryTab =
  | "all"
  | "new_5d"
  | "ready_to_scale"
  | "weekly_breakout"
  | "active"
  | "stopped";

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
    | "BENCHMARK"
    | "SIMULATED_BUDGET"
    | null;
  calculation_mode?: "SOURCE" | "ESTIMATED" | "SIMULATED" | "INSUFFICIENT_DATA";
  conversion_basis?: "clicks" | "reach" | null;
  is_benchmark?: boolean;
  confidence?: "high" | "medium" | "low" | "unavailable" | null;
  reason_codes: string[];
  unit: string;
  currency: string | null;
  evidence_references: string[];
  methodology: string | null;
  expires_at: string | null;
}

export interface DeliveryAssumptions {
  daily_impressions: ScenarioValues;
  cpm: ScenarioValues;
  frequency: ScenarioValues;
  currency: string;
}

export interface PredictivePerformance {
  mode: "SCENARIO" | "INSUFFICIENT_DATA";
  estimation_method: "delivery_scenario_v1";
  confidence_level: "low" | "unavailable";
  running_days?: number | null;
  observed_group_size?: number | null;
  parameters: DeliveryAssumptions | null;
  currency: string | null;
  estimated_spend_min: string | number | null;
  estimated_spend_base: string | number | null;
  estimated_spend_max: string | number | null;
  estimated_reach_min: number | null;
  estimated_reach_base: number | null;
  estimated_reach_max: number | null;
  burst_index: number | null;
  scaling_score: number | null;
  benchmark_source: Record<string, string>;
  assumptions: string[];
  calculated_at: string;
}

export interface AdAnalytics {
  contract_version: string;
  comparison_context?: { currency?: string | null; metric_scope?: { geographic_scope: string } } | null;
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
  benchmark_configuration?: {
    kind: string;
    source_reference: string;
    last_updated?: string | null;
    methodology: string;
  }[];
  budget_projection: {
    projected_budget: AnalyticsMetric;
    disclaimer: string;
  };
  winning_product_score?: AnalyticsMetric;
  data_quality_score?: AnalyticsMetric;
  burst_index: AnalyticsMetric;
  scaling_score: AnalyticsMetric;
  duplicate_statistics: {
    duplicate_count: number | null;
    similar_creative_count: number | null;
    classification: string | null;
    status: "AVAILABLE" | "INSUFFICIENT_DATA";
    reason_codes?: string[];
    scope_note: string;
  };
  data_quality: "AVAILABLE" | "PARTIAL" | "INSUFFICIENT_DATA";
  evidence: string[];
  calculation_methodology: string[];
  limitations: string[];
}

export interface LocalSearchAd {
  total_reach?: number | null;
  page_likes?: number | null;
  creative_count?: number | null;
  collation_count?: number | null;
  uk_total_reach?: number | null;
  video_views?: number | null;
  ctr?: number | null;
  cpm?: number | null;
  cpc?: number | null;
  country?: string | null;
  domain?: string | null;
  collation_id?: string | null;
  display_format?: string | null;
  gated_type?: string | null;
  ad_library_url?: string | null;
  snapshot_url?: string | null;
  creation_time?: string | null;
  beneficiary?: string | null;
  payer?: string | null;
  currency?: string | null;
  spend_text?: string | null;
  impressions_text?: string | null;
  estimated_audience_size_text?: string | null;
  countries?: string[] | null;
  languages?: string[] | null;
  page_categories?: string[] | null;
  images?: string[] | null;
  videos?: string[] | null;
  thumbnails?: string[] | null;
  creative_bodies?: string[] | null;
  creative_titles?: string[] | null;
  creative_descriptions?: string[] | null;
  creative_captions?: string[] | null;
  extra_texts?: string[] | null;
  extra_links?: string[] | null;
  target_countries?: string[] | null;
  payers?: string[] | null;
  beneficiaries?: string[] | null;
  categories?: string[] | null;
  included_locations?: Record<string, unknown>[] | null;
  delivery_by_region?: Record<string, unknown>[] | null;
  demographic_distribution?: Record<string, unknown>[] | null;
  target_regions?: (Record<string, unknown> | string)[] | null;
  branded_content?: Record<string, unknown> | null;
  regional_regulation_data?: Record<string, unknown> | null;
  engagement?: Record<string, unknown> | null;
  spend?: MetricRange | string | null;
  estimated_audience_size?: MetricRange | number | string | null;
  frequency?: MetricRange | number | null;
  clicks?: MetricRange | number | null;
  page_avatar_url?: string | null;
  cta_type?: string | null;
  active_duration_seconds?: number | null;
  ad_variant_count?: number | null;
  has_multiple_versions?: boolean | null;
  creative_variants?: Record<string, unknown>[] | null;
  grouped_ad_ids?: string[] | null;
  target_ages?: string[] | null;
  target_age_min?: number | null;
  target_age_max?: number | string | null;
  target_gender?: string | null;
  target_locations?: (Record<string, unknown> | string)[] | null;
  excluded_locations?: (Record<string, unknown> | string)[] | null;
  spend_min?: string | number | null;
  spend_max?: string | number | null;
  vn_total_reach?: number | null;
  eu_total_reach?: number | null;
  global_reach?: number | null;
  total_reach_by_location?: Record<string, unknown>[] | null;
  age_country_gender_reach_breakdown?: Record<string, unknown>[] | Record<string, unknown> | null;
  eu_demographic_breakdown?: Record<string, unknown>[] | null;
  eu_country_breakdown?: Record<string, unknown>[] | null;
  audience_delivery_scope?: string | null;
  regional_audience?: {
    scope: string;
    total_reach?: number | null;
    target_age_min?: number | null;
    target_age_max?: number | string | null;
    target_gender?: string | null;
    target_locations?: (Record<string, unknown> | string)[] | null;
    age_country_gender_reach_breakdown?: Record<string, unknown>[] | Record<string, unknown> | null;
  }[] | null;
  reach_by_country?: Record<string, unknown>[] | Record<string, unknown> | null;
  reach_by_age?: Record<string, unknown>[] | Record<string, unknown> | null;
  reach_by_gender?: Record<string, unknown>[] | Record<string, unknown> | null;
  beneficiary_payers?: Record<string, unknown>[] | Record<string, unknown> | null;
  advertiser_information?: Record<string, unknown> | null;
  paid_for_by?: string | null;
  observed_at?: string | null;
  field_sources?: Record<string, string>;
  details_checked_at?: string | null;
  reach_history?: { observed_at: string; provider: string; scope: string; reach: number }[];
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
  predictive?: PredictivePerformance | null;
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
  duplicate_scope_note?: string | null;
  scoring_scope_note?: string | null;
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
  data_source: "local" | "gateway" | "hybrid" | "meta_official";
  meta_official_requests_made?: number;
  freshness_status: string;
  coverage_status: string;
  last_observed_at: string | null;
  upstream_attempted?: boolean;
  upstream_status?: string;
  gateway_requests_made?: number;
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
  tab_rule?: string;
  search_response?: LocalFirstSearchResponse | null;
  items: LocalSearchAd[];
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
  data_source?: "local";
  upstream_attempted?: boolean;
  upstream_status?: string;
  freshness_status?: string;
  coverage_status?: string;
  last_observed_at?: string | null;
  applied_sort?: LocalSortField;
  sort_direction?: LocalSortDirection;
  disclaimer: string;
}

export interface DiscoveryFeedResponse {
  tab: DiscoveryTab;
  seed: string;
  items: LocalSearchAd[];
  returned_count: number;
  page_size: number;
  has_more: boolean;
  next_cursor: string | null;
  data_source: "local";
  upstream_attempted: false;
  upstream_status: string;
  freshness_status: string;
  coverage_status: string;
  last_observed_at: string | null;
  excluded_count: number;
  diversity_enabled: boolean;
  disclaimer: string;
}

export interface AdDetailEnrichmentResponse {
  ad: LocalSearchAd;
  enrichment_attempted: boolean;
  enrichment_status: string;
  gateway_requests_made: number;
  message: string;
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
  session_id: string;
  expires_in_seconds: number;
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
  cycle_search_limit?: number | null;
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
    cycle_used?: number | null;
    cycle_limit?: number | null;
    cycle_resets_at?: string | null;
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
  platform: string;
  library_id: string;
  page_id: string | null;
  page_name: string | null;
  title: string | null;
  current_status: string;
  start_date: string | null;
  end_date: string | null;
  first_seen_at: string;
  last_seen_at: string;
  snapshots: Array<{
    snapshot_id: string;
    snapshot_date: string;
    observed_at: string;
    last_confirmed_at: string;
    confirmation_count: number;
    source_updated_at: string | null;
    provider: string;
    page_id: string | null;
    status: string;
    impressions_min: number | null;
    impressions_max: number | null;
    creative_count: number;
    creative_signature: string | null;
    verified_domains: string[];
    creative_group_id: string | null;
    creative_group_key: string | null;
    creative_group_classification: string | null;
    creative_group_member_count: number | null;
    observed_scope: string;
    data_quality: string;
    evidence: Record<string, unknown> | null;
  }>;
  returned_snapshot_count: number;
  has_more_snapshots: boolean;
  next_snapshot_cursor: string | null;
  data_coverage: {
    window_start: string;
    window_end: string;
    requested_days: number;
    observed_days: number;
    missing_days: number;
    coverage_ratio: number;
    has_gaps: boolean;
    missing_observation_dates: string[];
    interpolated: boolean;
  };
  missing_observation_dates: string[];
  provenance: {
    observed_scope: string;
    permitted_providers: string[];
    report_cutoff_at_utc: string;
    report_cutoff_date: string;
    timezone_name: string;
    latest_observation_at: string | null;
    latest_confirmed_at: string | null;
    methodology: string;
    data_limitations: string[];
    disclaimer: string;
  };
}

export interface RelatedAdsPage {
  items: Array<{
    ad: LocalSearchAd;
    relation_reason: "same_fanpage" | "same_verified_domain" | "same_creative_group";
    relation_reference: string;
    relation_note: string;
  }>;
  returned_count: number;
  has_more: boolean;
  next_cursor: string | null;
  relation_reason?: string;
  relation_reference?: string;
  observed_scope?: string;
  disclaimer?: string;
  upstream_attempted?: boolean;
  gateway_requests_made?: number;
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

export type BenchmarkIntelligenceClassification =
  | "OBSERVED"
  | "USER_PROVIDED"
  | "ADMIN_CONFIGURED"
  | "ESTIMATED"
  | "UNAVAILABLE";

export type ConfidenceLevel = "high" | "medium" | "low" | "unavailable";
export type BudgetPlanStatus = "AVAILABLE" | "PARTIAL" | "INSUFFICIENT_DATA";
export type ScenarioName = "conservative" | "base" | "optimistic";

export interface ScenarioPlanMetrics {
  scenario: ScenarioName;
  status: BudgetPlanStatus;
  missing_fields: string[];
  cpm: string | number | null;
  frequency: string | number | null;
  ctr: string | number | null;
  cvr: string | number | null;
  total_budget: string | number | null;
  daily_budget: string | number | null;
  impressions: number | null;
  reach: number | null;
  clicks: number | null;
  conversations: number | null;
  cpc: string | number | null;
  cost_per_conversation: string | number | null;
  cost_per_reach: string | number | null;
  cost_per_1000_reach: string | number | null;
}

export interface CampaignScenarioBreakdown {
  conservative: ScenarioPlanMetrics;
  base: ScenarioPlanMetrics;
  optimistic: ScenarioPlanMetrics;
  disclaimer: string;
}

export interface BenchmarkSnapshotParameter {
  parameter_name:
    | "cpm"
    | "frequency"
    | "ctr"
    | "conversation_rate"
    | "cost_per_reach"
    | "cpc"
    | "cost_per_conversation";
  classification: BenchmarkIntelligenceClassification;
  unit: string;
  currency: string | null;
  conservative_value: string | number | null;
  base_value: string | number | null;
  optimistic_value: string | number | null;
  country: string | null;
  industry: string | null;
  publisher_platform: string | null;
  campaign_objective: string | null;
  sample_size: number | null;
  data_source: string | null;
  confidence_level: ConfidenceLevel;
  observation_period_start: string | null;
  observation_period_end: string | null;
  last_updated: string | null;
  version: string | null;
  configuration_version: string | null;
  note: string | null;
}

export interface BudgetPlanResult {
  mode: "results_to_budget" | "budget_to_results";
  objective: "reach" | "traffic" | "messages";
  target_metric: "reach" | "impressions" | "clicks" | "conversations";
  currency: string;
  campaign_duration_days: number;
  measurement_context: {
    source_provider: string;
    metric_scope: {
      geographic_scope: string;
      platform: string;
      media_type: string | null;
      industry: string | null;
      ad_objective: string | null;
    };
    currency: string | null;
  };
  estimated_total_budget: AnalyticsMetric;
  estimated_daily_budget: AnalyticsMetric;
  expected_results: AnalyticsMetric;
  analytics: AdAnalytics;
  parameter_provenance: Array<{
    parameter_name: string;
    source_kind: string;
    metric: AnalyticsMetric;
    is_user_assumption: boolean;
    reference: string | null;
    benchmark_version: string | null;
    configuration_version: string | null;
    note: string | null;
  }>;
  has_user_assumptions: boolean;
  has_verified_benchmarks: boolean;
  has_verified_evidence: boolean;
  formula_version: string;
  analytics_version: string;
  plan_status: BudgetPlanStatus;
  missing_fields: string[];
  budget_input_type: "total" | "daily";
  input_daily_budget: string | number | null;
  scenario_breakdown: CampaignScenarioBreakdown | null;
  benchmark_snapshot: BenchmarkSnapshotParameter[];
  cvr_definition: string;
  confidence_level: ConfidenceLevel;
  benchmark_fingerprint: string;
  benchmark_versions: string[];
  assumptions: string[];
  data_limitations: string[];
  daily_budget_disclaimer: string;
}

export interface CampaignPlan {
  contract_version?: string;
  plan_name: string;
  objective: "reach" | "traffic" | "messages";
  country_code?: string | null;
  geographic_scope: string;
  platform?: string;
  publisher_platforms: string[];
  currency: string;
  creative_format: string;
  start_date?: string | null;
  end_date?: string | null;
  campaign_duration_days: number;
  budget_mode: "results_to_budget" | "budget_to_results";
  target_metric: "reach" | "impressions" | "clicks" | "conversations";
  target_results?: number | null;
  total_budget_input?: string | number | null;
  daily_budget_input?: string | number | null;
  budget_input_type?: "total" | "daily";
  total_budget: AnalyticsMetric;
  daily_budget: AnalyticsMetric;
  plan_status?: BudgetPlanStatus;
  missing_fields?: string[];
  scenario_breakdown?: CampaignScenarioBreakdown | null;
  benchmark_snapshot?: BenchmarkSnapshotParameter[];
  cvr_definition?: string;
  formula_version?: string;
  benchmark_version?: string[];
  budget_plan: BudgetPlanResult;
  ad_group_templates: Array<{
    group_key: string;
    name: string;
    role: string;
    allocation_percent: string | number;
    allocated_total_budget: AnalyticsMetric;
    allocated_daily_budget: AnalyticsMetric;
    recommended_placements: string[];
  }>;
  source_origin?: string;
  product_input?: {
    product_name: string;
    brand?: string | null;
    category?: string | null;
    price_point?: string | number | null;
    currency?: string | null;
    landing_url?: string | null;
  } | null;
  product_profile?: {
    name?: string | null;
    brand?: string | null;
    model?: string | null;
    category?: string | null;
  } | null;
  reference_ad_copy?: Array<{
    provider: string;
    library_id: string;
    page_id?: string | null;
    page_name?: string | null;
    title?: string | null;
    body?: string | null;
    description?: string | null;
    cta_text?: string | null;
    landing_url?: string | null;
    redacted?: boolean;
    redacted_reason?: string | null;
  }>;
  editable_copy?: {
    headline?: string | null;
    primary_text?: string | null;
    description?: string | null;
    cta_text?: string | null;
    landing_url?: string | null;
  };
  assumptions?: string[];
  data_limitations?: string[];
  created_from_plan_input?: Record<string, unknown>;
  disclaimer: string;
}

export interface CampaignDraft {
  draft_id: string;
  tenant_id?: string;
  owner_user_id?: string;
  version: number;
  status: "draft" | "ready" | "archived";
  copied_from_draft_id?: string | null;
  created_at?: string;
  updated_at: string;
  plan: CampaignPlan;
}

export interface BenchmarkSuggestionResponse {
  geographic_scope: string;
  currency: string;
  platform: string;
  publisher_platform: string | null;
  industry: string | null;
  objective: "reach" | "traffic" | "messages";
  benchmarks: Record<string, BenchmarkSnapshotParameter>;
  benchmark_fingerprint: string;
  disclaimer: string;
}

export interface OwnedCampaignObservationInput {
  campaign_id?: string | null;
  campaign_name?: string | null;
  date_start: string;
  date_end: string;
  currency: string;
  spend: string | number;
  impressions: number;
  reach?: number | null;
  clicks?: number | null;
  conversations?: number | null;
  scope_type: "campaign_aggregate" | "daily_rows";
}

export interface CalibratedMetricSummary {
  metric_name: string;
  classification: BenchmarkIntelligenceClassification;
  value: string | number | null;
  unit: string;
  currency: string | null;
  formula: string;
  numerator: string | number | null;
  denominator: string | number | null;
  unavailable_reason: string | null;
}

export interface BenchmarkCalibrationResult {
  currency: string;
  observation_count: number;
  observation_days: number;
  observation_start: string;
  observation_end: string;
  early_calibration_window: boolean;
  confidence_level: ConfidenceLevel;
  formula_version: string;
  total_spend: string | number;
  total_impressions: number;
  valid_unique_reach: number | null;
  total_clicks: number | null;
  total_conversations: number | null;
  cpm: CalibratedMetricSummary;
  frequency: CalibratedMetricSummary;
  ctr: CalibratedMetricSummary;
  conversation_rate: CalibratedMetricSummary;
  cpc: CalibratedMetricSummary;
  cost_per_conversation: CalibratedMetricSummary;
  suggested_assumptions: Record<string, unknown> | null;
  warnings: string[];
  methodology: string[];
  cvr_definition: string;
}
