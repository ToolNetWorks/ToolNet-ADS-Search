export interface AdminUserSummary {
  user_id: string;
  tenant_id: string;
  tenant_name: string;
  email: string;
  full_name: string;
  role: "customer" | "admin";
  status: string;
  active_plan_code: string | null;
  last_login_at: string | null;
  created_at: string;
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

export type BenchmarkDataSourceType =
  | "OBSERVED"
  | "USER_PROVIDED"
  | "ADMIN_CONFIGURED"
  | "ESTIMATED"
  | "UNAVAILABLE";

export type BenchmarkConfidenceLevel = "high" | "medium" | "low" | "unavailable";

export interface BenchmarkSummary {
  benchmark_id: string;
  kind:
    | "daily_budget"
    | "cpm"
    | "frequency"
    | "ctr"
    | "conversation_rate"
    | "cpc"
    | "cost_per_conversation";
  geographic_scope: string;
  platform: string;
  media_type: string | null;
  currency: string | null;
  industry: string | null;
  ad_objective: string | null;
  publisher_platform: string | null;
  budget_basis?: "per_ad_day" | "shared_campaign_day" | null;
  conversion_basis?: "reach" | "clicks" | null;
  rate_unit: "fraction" | "percent";
  lower_bound: string | number;
  upper_bound: string | number;
  base_value: string | number | null;
  conservative_value: string | number | null;
  effective_base_value: string | number | null;
  optimistic_value: string | number | null;
  valid_from: string;
  valid_until: string;
  source_reference: string;
  methodology: string;
  benchmark_version: string;
  configuration_version: string;
  verified: boolean;
  is_revoked: boolean;
  revoked_at: string | null;
  revoked_reason: string | null;
  data_source_type: BenchmarkDataSourceType;
  sample_size: number | null;
  confidence_level: BenchmarkConfidenceLevel | null;
  observation_period_start: string | null;
  observation_period_end: string | null;
  formula_version: string;
  updated_at: string;
}

export interface BenchmarkMutationResponse {
  benchmark: BenchmarkSummary;
  estimates_invalidated: number;
  analytics_invalidated: number;
}

export interface AdminPolicyConfigSummary {
  policy_key: string;
  freshness_threshold_seconds: number;
  collector_batch_size: number;
  collector_max_pages_per_job: number;
  collector_max_concurrent_jobs: number;
  history_retention_days: number;
  retention_batch_size: number;
  allow_live_refresh_for_paid_tiers: boolean;
  discovery_feed_page_size: number;
  discovery_prioritize_active: boolean;
  discovery_prioritize_media: boolean;
  discovery_prioritize_recent: boolean;
  discovery_prioritize_scored: boolean;
  discovery_diversity_enabled: boolean;
  effective_from: string;
  notes: string | null;
  updated_at: string;
}

export interface AdminPaymentSummary {
  transaction_id: string;
  order_code: string;
  tenant_id: string;
  tenant_name: string;
  plan_code: string;
  provider: string;
  amount_expected: string | number;
  amount_paid: string | number | null;
  currency: string;
  status: string;
  external_reference: string | null;
  paid_at: string | null;
  created_at: string;
}

export interface AdminWebhookSummary {
  webhook_id: string;
  provider: string;
  external_event_id: string;
  order_code: string | null;
  processing_status: string;
  amount_received: string | number | null;
  error_reason: string | null;
  received_at: string;
}

export interface AdminCollectorJobSummary {
  job_id: string;
  provider: string;
  operation: string;
  status: string;
  records_received: number;
  records_inserted: number;
  records_updated: number;
  records_skipped: number;
  error_code: string | null;
  started_at: string;
  completed_at: string | null;
}

export interface AdminAuditLogEntry {
  audit_id: string;
  actor_user_id: string | null;
  actor_email: string;
  action: string;
  target_type: string;
  target_id: string;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  effective_at: string;
  created_at: string;
}

export interface SharedWarehouseStats {
  total_unique_ads: number;
  total_fanpages_collected: number;
  new_ads_today: number;
  active_ads_count: number;
  ads_with_image_count: number;
  ads_with_video_count: number;
  discovery_feed_serves_today: number;
  discovery_feed_serves_total: number;
  local_cache_requests_today: number;
  local_cache_requests_total: number;
  gateway_requests_today: number;
  gateway_requests_total: number;
}

export interface AdminOverviewStats {
  generated_at: string;
  total_users: number;
  total_tenants: number;
  active_subscriptions: number;
  paid_revenue_total: string | number;
  customer_operations_today: Record<string, number>;
  upstream_requests_today: number;
  ai_requests_today: number;
  media_download_stats: {
    authorized_requests_granted: number;
    reported_client_completions: number;
    rejected_before_authorization: number;
    by_delivery_method: Record<string, number>;
    by_asset_kind: Record<string, number>;
    by_provider: Record<string, number>;
    by_reason_code: Record<string, number>;
    counts_note: string;
  };
  shared_warehouse: SharedWarehouseStats;
  quota_separation_note: string;
}

export interface RetentionReport {
  dry_run: boolean;
  executed_at: string;
  ads_deleted: number;
  sources_quarantined: number;
  estimates_invalidated: number;
  analytics_invalidated: number;
  has_more_work: boolean;
}
