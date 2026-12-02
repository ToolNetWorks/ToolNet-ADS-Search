"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { customerApi, getStoredTokens, setStoredTokens } from "@/lib/api";
import type {
  TenantSubscriptionSummary,
  TenantSummary,
  UserSummary,
  WorkspaceUsageSummary,
} from "@/types/api";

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
  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<UserSummary | null>(null);
  const [tenant, setTenant] = useState<TenantSummary | null>(null);
  const [subscription, setSubscription] = useState<TenantSubscriptionSummary | null>(null);
  const [usage, setUsage] = useState<WorkspaceUsageSummary | null>(null);

  const refreshWorkspace = useCallback(async () => {
    const tokens = getStoredTokens();
    if (!tokens) {
      setUser(null);
      setTenant(null);
      setSubscription(null);
      setUsage(null);
      setLoading(false);
      return;
    }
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
    } catch {
      setStoredTokens(null);
      setUser(null);
      setTenant(null);
      setSubscription(null);
      setUsage(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshWorkspace();
  }, [refreshWorkspace]);

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await customerApi.login({ email, password });
      setStoredTokens({
        accessToken: res.tokens.access_token,
        refreshToken: res.tokens.refresh_token,
      });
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
      const res = await customerApi.register(payload);
      setStoredTokens({
        accessToken: res.tokens.access_token,
        refreshToken: res.tokens.refresh_token,
      });
      await refreshWorkspace();
    },
    [refreshWorkspace],
  );

  const logout = useCallback(async (revokeAll = false) => {
    try {
      await customerApi.logout(revokeAll);
    } catch {
      // Clear local tokens even when server session already expired
    } finally {
      setStoredTokens(null);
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
