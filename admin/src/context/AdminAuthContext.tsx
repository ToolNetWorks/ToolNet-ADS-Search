"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { adminApi } from "@/lib/api";

interface AdminIdentity {
  user_id: string;
  email: string;
  full_name: string;
  role: "admin";
}

interface AdminAuthValue {
  loading: boolean;
  admin: AdminIdentity | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AdminAuthContext = createContext<AdminAuthValue | null>(null);

export function AdminAuthProvider({ children }: { children: React.ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [admin, setAdmin] = useState<AdminIdentity | null>(null);

  const loadSession = useCallback(async () => {
    try {
      const profile = await adminApi.getProfile();
      if (profile.user.role !== "admin") {
        setAdmin(null);
      } else {
        setAdmin({
          user_id: profile.user.user_id,
          email: profile.user.email,
          full_name: profile.user.full_name,
          role: "admin",
        });
      }
    } catch {
      setAdmin(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSession();
  }, [loadSession]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await adminApi.login(email, password);
    if (res.user.role !== "admin") {
      throw new Error("INSUFFICIENT_ROLE: Tài khoản không có quyền Admin.");
    }
    setAdmin({
      user_id: res.user.user_id,
      email: res.user.email,
      full_name: res.user.full_name,
      role: "admin",
    });
  }, []);

  const logout = useCallback(async () => {
    try {
      await adminApi.logout();
    } catch {
      // The server logout also revokes via the refresh cookie when access expired.
    } finally {
      setAdmin(null);
    }
  }, []);

  return (
    <AdminAuthContext.Provider value={{ loading, admin, login, logout }}>
      {children}
    </AdminAuthContext.Provider>
  );
}

export function useAdminAuth(): AdminAuthValue {
  const ctx = useContext(AdminAuthContext);
  if (!ctx) throw new Error("useAdminAuth must be used inside AdminAuthProvider");
  return ctx;
}
