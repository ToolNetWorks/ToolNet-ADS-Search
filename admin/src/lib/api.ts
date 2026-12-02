import type {
  AdminAuditLogEntry,
  AdminCollectorJobSummary,
  AdminOverviewStats,
  AdminPaymentSummary,
  AdminPolicyConfigSummary,
  AdminUserSummary,
  AdminWebhookSummary,
  BenchmarkMutationResponse,
  BenchmarkSummary,
  RetentionReport,
  SubscriptionPlanSummary,
} from "@/types/admin";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://localhost:8000/api/v1";

const ADMIN_TOKEN_KEY = "toolnet_admin_tokens_v1";

export class AdminApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export interface AdminTokens {
  accessToken: string;
  refreshToken: string;
}

export function getAdminTokens(): AdminTokens | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(ADMIN_TOKEN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<AdminTokens>;
    if (parsed.accessToken && parsed.refreshToken) {
      return { accessToken: parsed.accessToken, refreshToken: parsed.refreshToken };
    }
    return null;
  } catch {
    return null;
  }
}

export function setAdminTokens(tokens: AdminTokens | null): void {
  if (typeof window === "undefined") return;
  if (!tokens) {
    window.localStorage.removeItem(ADMIN_TOKEN_KEY);
    return;
  }
  window.localStorage.setItem(ADMIN_TOKEN_KEY, JSON.stringify(tokens));
}

async function request<T>(
  path: string,
  options: RequestInit & { auth?: boolean } = {},
): Promise<T> {
  const { auth = true, headers, ...init } = options;
  const reqHeaders = new Headers(headers);
  if (!reqHeaders.has("Content-Type")) {
    reqHeaders.set("Content-Type", "application/json");
  }
  const tokens = auth ? getAdminTokens() : null;
  if (auth && tokens) {
    reqHeaders.set("Authorization", `Bearer ${tokens.accessToken}`);
  }
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers: reqHeaders });
  if (!res.ok) {
    try {
      const errBody = (await res.json()) as { error?: { code?: string; message?: string } };
      throw new AdminApiError(
        res.status,
        errBody.error?.code ?? `HTTP_${res.status}`,
        errBody.error?.message ?? `HTTP ${res.status}`,
      );
    } catch (e) {
      if (e instanceof AdminApiError) throw e;
      throw new AdminApiError(res.status, `HTTP_${res.status}`, `HTTP ${res.status}`);
    }
  }
  return (await res.json()) as T;
}

export const adminApi = {
  login: (email: string, password: string) =>
    request<{
      user: { user_id: string; email: string; full_name: string; role: "customer" | "admin" };
      tokens: { access_token: string; refresh_token: string };
    }>("/auth/login", {
      method: "POST",
      auth: false,
      body: JSON.stringify({ email, password }),
    }),

  getProfile: () =>
    request<{
      user: { user_id: string; email: string; full_name: string; role: "customer" | "admin" };
    }>("/users/me"),

  logout: () =>
    request<{ revoked_sessions: number }>("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ revoke_all: false }),
    }),

  getOverview: () => request<AdminOverviewStats>("/admin/overview"),
  listUsers: (emailQuery?: string) =>
    request<AdminUserSummary[]>(
      `/admin/users${emailQuery ? `?email_query=${encodeURIComponent(emailQuery)}` : ""}`,
    ),
  updateUserStatus: (userId: string, status: "active" | "suspended", reason: string) =>
    request<AdminUserSummary>(`/admin/users/${userId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status, reason }),
    }),

  listPlans: () => request<SubscriptionPlanSummary[]>("/admin/plans"),
  createPlan: (payload: Record<string, unknown>) =>
    request<SubscriptionPlanSummary>("/admin/plans", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updatePlan: (planCode: string, payload: Record<string, unknown>) =>
    request<SubscriptionPlanSummary>(`/admin/plans/${encodeURIComponent(planCode)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  assignPlan: (payload: { tenant_id: string; plan_code: string; reason: string }) =>
    request<unknown>("/admin/subscriptions/assign", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listBenchmarks: (filters?: {
    include_revoked?: boolean;
    geographic_scope?: string;
    industry?: string;
    ad_objective?: string;
    kind?: string;
  }) => {
    const sp = new URLSearchParams();
    if (filters?.include_revoked !== undefined) {
      sp.set("include_revoked", String(filters.include_revoked));
    }
    if (filters?.geographic_scope) sp.set("geographic_scope", filters.geographic_scope);
    if (filters?.industry) sp.set("industry", filters.industry);
    if (filters?.ad_objective) sp.set("ad_objective", filters.ad_objective);
    if (filters?.kind) sp.set("kind", filters.kind);
    const qs = sp.toString();
    return request<BenchmarkSummary[]>(`/admin/benchmarks${qs ? `?${qs}` : ""}`);
  },
  createBenchmark: (payload: Record<string, unknown>) =>
    request<BenchmarkMutationResponse>("/admin/benchmarks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateBenchmark: (benchmarkId: string, payload: Record<string, unknown>) =>
    request<BenchmarkMutationResponse>(`/admin/benchmarks/${benchmarkId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  revokeBenchmark: (benchmarkId: string, reason: string) =>
    request<BenchmarkMutationResponse>(`/admin/benchmarks/${benchmarkId}/revoke`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  getPolicies: () => request<AdminPolicyConfigSummary>("/admin/policies"),
  updatePolicies: (payload: Record<string, unknown>) =>
    request<AdminPolicyConfigSummary>("/admin/policies", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  listPayments: () => request<AdminPaymentSummary[]>("/admin/payments"),
  listWebhooks: () => request<AdminWebhookSummary[]>("/admin/webhooks"),
  listCollectorJobs: () => request<AdminCollectorJobSummary[]>("/admin/collector-jobs"),
  runRetention: (dryRun: boolean) =>
    request<RetentionReport>("/admin/retention/run", {
      method: "POST",
      body: JSON.stringify({ dry_run: dryRun }),
    }),
  listAuditLogs: (filters?: { target_type?: string; target_id?: string; limit?: number }) => {
    const sp = new URLSearchParams();
    if (filters?.target_type) sp.set("target_type", filters.target_type);
    if (filters?.target_id) sp.set("target_id", filters.target_id);
    if (filters?.limit) sp.set("limit", String(filters.limit));
    const qs = sp.toString();
    return request<AdminAuditLogEntry[]>(`/admin/audit-logs${qs ? `?${qs}` : ""}`);
  },
};
