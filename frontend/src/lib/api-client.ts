import axios, { type AxiosError, type InternalAxiosRequestConfig } from "axios";

import type { ApiErrorEnvelope, RefreshResponse } from "@/types/api";

/**
 * Security: Access tokens stay strictly in memory (never localStorage/sessionStorage).
 * Refresh tokens remain inside HttpOnly cookies scoped to `/api/v1/auth`.
 */
let inMemoryAccessToken: string | null = null;
let activeRefreshPromise: Promise<string | null> | null = null;
let sessionExpiredHandler: (() => void) | null = null;

export const tokenStore = {
  get: (): string | null => inMemoryAccessToken,
  set: (token: string | null): void => {
    inMemoryAccessToken = token;
  },
  clear: (): void => {
    inMemoryAccessToken = null;
  },
};

export function registerSessionExpiredHandler(handler: (() => void) | null): void {
  sessionExpiredHandler = handler;
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;

  constructor(params: {
    status: number;
    code: string;
    message: string;
    details?: unknown;
    requestId?: string | null;
  }) {
    super(params.message);
    this.name = "ApiClientError";
    this.status = params.status;
    this.code = params.code;
    this.details = params.details ?? null;
    this.requestId = params.requestId ?? null;
  }
}

export function extractApiError(error: unknown): ApiClientError {
  if (error instanceof ApiClientError) {
    return error;
  }
  if (axios.isAxiosError(error)) {
    const axiosErr = error as AxiosError<ApiErrorEnvelope | { detail?: string }>;
    const status = axiosErr.response?.status ?? 0;
    const data = axiosErr.response?.data;
    if (data && typeof data === "object" && "error" in data && data.error) {
      return new ApiClientError({
        status,
        code: data.error.code || "API_ERROR",
        message: data.error.message || "Request failed.",
        details: data.error.details,
        requestId: data.error.request_id ?? null,
      });
    }
    if (data && typeof data === "object" && "detail" in data && typeof data.detail === "string") {
      return new ApiClientError({
        status,
        code: "HTTP_ERROR",
        message: data.detail,
      });
    }
    return new ApiClientError({
      status,
      code: status === 0 ? "NETWORK_ERROR" : "HTTP_ERROR",
      message:
        status === 0
          ? "Unable to reach the IARS backend service."
          : axiosErr.message || `Request failed with status ${status}.`,
    });
  }
  if (error instanceof Error) {
    return new ApiClientError({
      status: 0,
      code: "CLIENT_ERROR",
      message: error.message,
    });
  }
  return new ApiClientError({
    status: 0,
    code: "UNKNOWN_ERROR",
    message: "An unexpected error occurred.",
  });
}

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  timeout: 30000,
});

interface RetryableRequestConfig extends InternalAxiosRequestConfig {
  _retried?: boolean;
}

export async function refreshAccessTokenSingleFlight(): Promise<string | null> {
  if (activeRefreshPromise) {
    return activeRefreshPromise;
  }
  activeRefreshPromise = (async () => {
    try {
      const response = await axios.post<RefreshResponse>(
        `${API_BASE_URL}/api/v1/auth/refresh`,
        {},
        { withCredentials: true, timeout: 15000 }
      );
      const nextToken = response.data.access_token;
      tokenStore.set(nextToken);
      return nextToken;
    } catch {
      tokenStore.clear();
      return null;
    } finally {
      activeRefreshPromise = null;
    }
  })();
  return activeRefreshPromise;
}

const AUTH_SKIP_REFRESH_PATHS = [
  "/api/v1/auth/login",
  "/api/v1/auth/register",
  "/api/v1/auth/refresh",
];

apiClient.interceptors.request.use((config) => {
  const token = tokenStore.get();
  if (token && !config.headers.Authorization) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error: unknown) => {
    if (!axios.isAxiosError(error) || !error.config) {
      return Promise.reject(extractApiError(error));
    }
    const config = error.config as RetryableRequestConfig;
    const status = error.response?.status;
    const reqUrl = config.url ?? "";
    const skipRefresh = AUTH_SKIP_REFRESH_PATHS.some((p) => reqUrl.includes(p));

    if (status === 401 && !config._retried && !skipRefresh) {
      config._retried = true;
      const newToken = await refreshAccessTokenSingleFlight();
      if (newToken) {
        config.headers.Authorization = `Bearer ${newToken}`;
        return apiClient.request(config);
      }
      sessionExpiredHandler?.();
    }

    return Promise.reject(extractApiError(error));
  }
);
