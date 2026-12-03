"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  SESSION_INVALID_EVENT,
  clearCsrfToken,
  customerApi,
  isSessionInvalidError,
} from "@/lib/api";
import type {
  TenantSubscriptionSummary,
  TenantSummary,
  UserSummary,
  WorkspaceUsageSummary,
} from "@/types/api";

const AUTH_HINT_COOKIE = "__Host-toolnet-customer-auth-hint";

export function safeInternalPath(value: string | null | undefined): string | null {
  if (!value) return null;
  const path = value.trim();
  if (!path.startsWith("/") || path.startsWith("//") || path.includes("\\")) return null;
  if (/[\u0000-\u001f\u007f]/.test(path)) return null;

  try {
    const parsed = new URL(path, "https://toolnet.invalid");
    if (parsed.origin !== "https://toolnet.invalid") return null;
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return null;
  }
}

function hasCustomerSessionHint(): boolean {
  if (typeof document === "undefined") return false;
  return document.cookie
    .split(";")
    .some((cookie) => cookie.trim().startsWith(`${AUTH_HINT_COOKIE}=`));
}

interface AuthContextValue {
  loading: boolean;
  authenticated: boolean;
  user: UserSummary | null;
  tenant: TenantSummary | null;
  subscription: TenantSubscriptionSummary | null;
  usage: WorkspaceUsageSummary | null;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: {
    email: string;
    password: string;
    full_name: string;
    workspace_name?: string;
  }) => Promise<void>;
  logout: (revokeAll?: boolean) => Promise<void>;
  refreshWorkspace: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<UserSummary | null>(null);
  const [tenant, setTenant] = useState<TenantSummary | null>(null);
  const [subscription, setSubscription] = useState<TenantSubscriptionSummary | null>(null);
  const [usage, setUsage] = useState<WorkspaceUsageSummary | null>(null);

  const clearAuthState = useCallback(() => {
    clearCsrfToken();
    setUser(null);
    setTenant(null);
    setSubscription(null);
    setUsage(null);
  }, []);

  const refreshWorkspace = useCallback(async () => {
    try {
      const [profile, sub, usg] = await Promise.all([
        customerApi.getProfile(),
        customerApi.getMySubscription().catch(() => null),
        customerApi.getMyUsage().catch(() => null),
      ]);
      setUser(profile.user);
      setTenant(profile.tenant);
      setSubscription(sub);
      setUsage(usg);
    } catch (error) {
      if (isSessionInvalidError(error)) {
        clearAuthState();
      }
      // Network/timeout/5xx errors keep the last known workspace state. They are
      // not evidence that the refresh token was revoked.
    } finally {
      setLoading(false);
    }
  }, [clearAuthState]);

  useEffect(() => {
    const handleSessionInvalid = () => {
      clearAuthState();
      if (typeof window === "undefined") return;
      if (window.location.pathname === "/login") return;
      if (!hasCustomerSessionHint()) return;

      const returnTo = safeInternalPath(
        `${window.location.pathname}${window.location.search}${window.location.hash}`,
      );
      router.replace(returnTo ? `/login?next=${encodeURIComponent(returnTo)}` : "/login");
    };

    window.addEventListener(SESSION_INVALID_EVENT, handleSessionInvalid);
    return () => {
      window.removeEventListener(SESSION_INVALID_EVENT, handleSessionInvalid);
    };
  }, [clearAuthState, router]);

  useEffect(() => {
    void refreshWorkspace();
  }, [refreshWorkspace]);

  const login = useCallback(
    async (email: string, password: string) => {
      await customerApi.login({ email, password });
      await refreshWorkspace();
    },
    [refreshWorkspace],
  );

  const register = useCallback(
    async (payload: {
      email: string;
      password: string;
      full_name: string;
      workspace_name?: string;
    }) => {
      await customerApi.register(payload);
      await refreshWorkspace();
    },
    [refreshWorkspace],
  );

  const logout = useCallback(async (revokeAll = false) => {
    try {
      await customerApi.logout(revokeAll);
    } catch {
      // The server clears HttpOnly cookies even when their session has expired.
    } finally {
      clearCsrfToken();
      setUser(null);
      setTenant(null);
      setSubscription(null);
      setUsage(null);
    }
  }, []);

  return (
    <AuthContext.Provider
      value={{
        loading,
        authenticated: Boolean(user),
        user,
        tenant,
        subscription,
        usage,
        login,
        register,
        logout,
        refreshWorkspace,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
