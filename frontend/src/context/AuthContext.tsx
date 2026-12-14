import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";

import { authApi } from "@/api/endpoints";
import {
  refreshAccessTokenSingleFlight,
  registerSessionExpiredHandler,
  tokenStore,
} from "@/lib/api-client";
import type { LoginRequest, RegisterRequest, UserPublic } from "@/types/api";

interface AuthContextValue {
  user: UserPublic | null;
  isBootstrapping: boolean;
  isAuthenticated: boolean;
  login: (payload: LoginRequest) => Promise<UserPublic>;
  register: (payload: RegisterRequest) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = React.createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = React.useState<UserPublic | null>(null);
  const [isBootstrapping, setIsBootstrapping] = React.useState(true);

  React.useEffect(() => {
    registerSessionExpiredHandler(() => {
      tokenStore.clear();
      setUser(null);
      queryClient.clear();
    });
    return () => registerSessionExpiredHandler(null);
  }, [queryClient]);

  React.useEffect(() => {
    let active = true;
    (async () => {
      try {
        const refreshed = await refreshAccessTokenSingleFlight();
        if (!active) return;
        if (refreshed) {
          const me = await authApi.me();
          if (active) setUser(me);
        } else if (active) {
          setUser(null);
        }
      } catch {
        tokenStore.clear();
        if (active) setUser(null);
      } finally {
        if (active) setIsBootstrapping(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const login = React.useCallback(
    async (payload: LoginRequest) => {
      const resp = await authApi.login(payload);
      tokenStore.set(resp.access_token);
      setUser(resp.user);
      queryClient.clear();
      return resp.user;
    },
    [queryClient]
  );

  const register = React.useCallback(async (payload: RegisterRequest) => {
    await authApi.register(payload);
  }, []);

  const logout = React.useCallback(async () => {
    try {
      if (tokenStore.get()) {
        await authApi.logout();
      }
    } catch {
      // Clear local state cleanly even if token was already invalidated server-side.
    } finally {
      tokenStore.clear();
      setUser(null);
      queryClient.clear();
    }
  }, [queryClient]);

  return (
    <AuthContext.Provider
      value={{
        user,
        isBootstrapping,
        isAuthenticated: Boolean(user),
        login,
        register,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = React.useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
