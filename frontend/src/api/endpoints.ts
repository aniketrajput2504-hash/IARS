import axios from "axios";

import { apiClient } from "@/lib/api-client";
import type {
  AnalyzeAcceptedResponse,
  AnalyzeInterviewRequest,
  AssignmentCreateRequest,
  AssignmentResponse,
  AuditLogListResponse,
  CandidateInterviewDetailResponse,
  DetailedReportPayload,
  HealthResponse,
  InterviewDetailResponse,
  InterviewListResponse,
  LoginRequest,
  MediaDownloadResponse,
  PresignUploadRequest,
  PresignUploadResponse,
  RegisterRequest,
  RegisterResponse,
  ReportExportPdfUrlResponse,
  ReportReleaseRequest,
  ReportReleaseResponse,
  ReportRevokeRequest,
  ResumeMatchWithSessionResponse,
  ResumeUploadMatchResponse,
  SendEmailAcceptedResponse,
  SendEmailRequest,
  TaskRetryResponse,
  TaskStatusResponse,
  TokenResponse,
  TranscriptResponse,
  UploadCompleteResponse,
  UserAdminUpdateRequest,
  UserListResponse,
  UserPublic,
} from "@/types/api";

export const healthApi = {
  getHealth: async (): Promise<HealthResponse> => {
    const res = await apiClient.get<HealthResponse>("/api/v1/health");
    return res.data;
  },
};

export const authApi = {
  register: async (payload: RegisterRequest): Promise<RegisterResponse> => {
    const res = await apiClient.post<RegisterResponse>("/api/v1/auth/register", payload);
    return res.data;
  },
  login: async (payload: LoginRequest): Promise<TokenResponse> => {
    const res = await apiClient.post<TokenResponse>("/api/v1/auth/login", payload);
    return res.data;
  },
  logout: async (): Promise<void> => {
    await apiClient.post("/api/v1/auth/logout", {});
  },
  me: async (): Promise<UserPublic> => {
    const res = await apiClient.get<UserPublic>("/api/v1/auth/me");
    return res.data;
  },
};

export const interviewsApi = {
  list: async (params: {
    status?: string;
    job_role?: string;
    search?: string;
    page?: number;
    page_size?: number;
  }): Promise<InterviewListResponse> => {
    const cleanParams = Object.fromEntries(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== "")
    );
    const res = await apiClient.get<InterviewListResponse>("/api/v1/interviews", {
      params: cleanParams,
    });
    return res.data;
  },
  getDetail: async (
    sessionId: string
  ): Promise<CandidateInterviewDetailResponse | InterviewDetailResponse> => {
    const res = await apiClient.get<
      CandidateInterviewDetailResponse | InterviewDetailResponse
    >(`/api/v1/interviews/${sessionId}`);
    return res.data;
  },
  presign: async (payload: PresignUploadRequest): Promise<PresignUploadResponse> => {
    const res = await apiClient.post<PresignUploadResponse>("/api/v1/interviews/presign", payload);
    return res.data;
  },
  putDirectToPresignedUrl: async (params: {
    uploadUrl: string;
    uploadHeaders: Record<string, string>;
    file: File;
    onProgress?: (pct: number) => void;
  }): Promise<void> => {
    await axios.put(params.uploadUrl, params.file, {
      headers: params.uploadHeaders,
      withCredentials: false,
      timeout: 0,
      onUploadProgress: (evt) => {
        if (evt.total && params.onProgress) {
          params.onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
        }
      },
    });
  },
  confirmPresignedUpload: async (sessionId: string): Promise<UploadCompleteResponse> => {
    const res = await apiClient.post<UploadCompleteResponse>("/api/v1/interviews/upload", {
      session_id: sessionId,
    });
    return res.data;
  },
  uploadMultipart: async (
    formData: FormData,
    onProgress?: (pct: number) => void
  ): Promise<UploadCompleteResponse> => {
    const res = await apiClient.post<UploadCompleteResponse>(
      "/api/v1/interviews/upload",
      formData,
      {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 0,
        onUploadProgress: (evt) => {
          if (evt.total && onProgress) {
            onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
          }
        },
      }
    );
    return res.data;
  },
  analyze: async (
    sessionId: string,
    payload?: AnalyzeInterviewRequest
  ): Promise<AnalyzeAcceptedResponse> => {
    const res = await apiClient.post<AnalyzeAcceptedResponse>(
      `/api/v1/interviews/${sessionId}/analyze`,
      payload ?? {}
    );
    return res.data;
  },
  getMediaUrl: async (sessionId: string): Promise<MediaDownloadResponse> => {
    const res = await apiClient.get<MediaDownloadResponse>(`/api/v1/interviews/${sessionId}/media`);
    return res.data;
  },
  getTranscript: async (sessionId: string, reason?: string): Promise<TranscriptResponse> => {
    const res = await apiClient.get<TranscriptResponse>(
      `/api/v1/interviews/${sessionId}/transcript`,
      {
        params: reason ? { reason } : undefined,
        headers: reason ? { "X-Access-Reason": reason } : undefined,
      }
    );
    return res.data;
  },
  exportJson: async (sessionId: string, reason?: string): Promise<DetailedReportPayload> => {
    const res = await apiClient.get<DetailedReportPayload>(
      `/api/v1/interviews/${sessionId}/export`,
      {
        params: { format: "json", ...(reason ? { reason } : {}) },
        headers: reason ? { "X-Access-Reason": reason } : undefined,
      }
    );
    return res.data;
  },
  exportPdfUrl: async (
    sessionId: string,
    reason?: string
  ): Promise<ReportExportPdfUrlResponse> => {
    const res = await apiClient.get<ReportExportPdfUrlResponse>(
      `/api/v1/interviews/${sessionId}/export`,
      {
        params: { format: "pdf", ...(reason ? { reason } : {}) },
        headers: reason ? { "X-Access-Reason": reason } : undefined,
      }
    );
    return res.data;
  },
  releaseReport: async (
    sessionId: string,
    payload: ReportReleaseRequest
  ): Promise<ReportReleaseResponse> => {
    const res = await apiClient.post<ReportReleaseResponse>(
      `/api/v1/interviews/${sessionId}/release`,
      payload
    );
    return res.data;
  },
  revokeRelease: async (
    sessionId: string,
    payload: ReportRevokeRequest
  ): Promise<ReportReleaseResponse> => {
    const res = await apiClient.post<ReportReleaseResponse>(
      `/api/v1/interviews/${sessionId}/revoke-release`,
      payload
    );
    return res.data;
  },
  deleteInterview: async (sessionId: string): Promise<{ message: string }> => {
    const res = await apiClient.delete<{ message: string }>(`/api/v1/interviews/${sessionId}`);
    return res.data;
  },
  assignInterviewer: async (
    sessionId: string,
    payload: AssignmentCreateRequest
  ): Promise<AssignmentResponse> => {
    const res = await apiClient.post<AssignmentResponse>(
      `/api/v1/interviews/${sessionId}/assignments`,
      payload
    );
    return res.data;
  },
  revokeAssignment: async (sessionId: string, userId: string): Promise<void> => {
    await apiClient.delete(`/api/v1/interviews/${sessionId}/assignments/${userId}`);
  },
};

export const tasksApi = {
  getStatus: async (taskId: string): Promise<TaskStatusResponse> => {
    const res = await apiClient.get<TaskStatusResponse>(`/api/v1/tasks/${taskId}`);
    return res.data;
  },
  retry: async (taskId: string): Promise<TaskRetryResponse> => {
    const res = await apiClient.post<TaskRetryResponse>(`/api/v1/tasks/${taskId}/retry`);
    return res.data;
  },
};

export const resumesApi = {
  uploadAndMatch: async (formData: FormData): Promise<ResumeUploadMatchResponse> => {
    const res = await apiClient.post<ResumeUploadMatchResponse>(
      "/api/v1/resumes/upload-and-match",
      formData,
      {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 60000,
      }
    );
    return res.data;
  },
  matchWithSession: async (formData: FormData): Promise<ResumeMatchWithSessionResponse> => {
    const res = await apiClient.post<ResumeMatchWithSessionResponse>(
      "/api/v1/resumes/match-with-session",
      formData,
      {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 60000,
      }
    );
    return res.data;
  },
};

export const notificationsApi = {
  sendEmail: async (payload: SendEmailRequest): Promise<SendEmailAcceptedResponse> => {
    const res = await apiClient.post<SendEmailAcceptedResponse>("/api/v1/email/send", payload);
    return res.data;
  },
};

export const usersApi = {
  list: async (params: {
    role?: string;
    is_active?: boolean;
    search?: string;
    page?: number;
    page_size?: number;
  }): Promise<UserListResponse> => {
    const cleanParams = Object.fromEntries(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== "")
    );
    const res = await apiClient.get<UserListResponse>("/api/v1/users", { params: cleanParams });
    return res.data;
  },
  update: async (userId: string, payload: UserAdminUpdateRequest): Promise<UserPublic> => {
    const res = await apiClient.patch<UserPublic>(`/api/v1/users/${userId}`, payload);
    return res.data;
  },
};

export const auditApi = {
  list: async (params: {
    actor_id?: string;
    action?: string;
    resource_type?: string;
    status?: string;
    from?: string;
    to?: string;
    page?: number;
    page_size?: number;
  }): Promise<AuditLogListResponse> => {
    const cleanParams = Object.fromEntries(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== "")
    );
    const res = await apiClient.get<AuditLogListResponse>("/api/v1/audit-logs", {
      params: cleanParams,
    });
    return res.data;
  },
};
