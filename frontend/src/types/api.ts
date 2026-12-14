export type UserRole = "admin" | "interviewer" | "candidate";
export type ExperienceLevel = "junior" | "mid" | "senior" | "lead";
export type ReportReleaseStatus = "pending" | "released" | "revoked";

export interface ApiErrorDetail {
  code: string;
  message: string;
  details: unknown;
  request_id?: string | null;
  timestamp?: string | null;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export interface UserPublic {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  full_name: string;
}

export interface RegisterResponse {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: UserPublic;
}

export interface RefreshResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface UserListResponse {
  items: UserPublic[];
  total: number;
  page: number;
  page_size: number;
}

export interface UserAdminUpdateRequest {
  role?: UserRole;
  is_active?: boolean;
}

export interface HealthResponse {
  status: string;
  version: string;
  checks: Record<string, string>;
}

export interface PresignUploadRequest {
  filename: string;
  content_type: string;
  file_size_bytes: number;
  job_role: string;
  experience_level: ExperienceLevel;
  candidate_name?: string | null;
  candidate_email?: string | null;
  candidate_consent: boolean;
}

export interface PresignUploadResponse {
  session_id: string;
  interview_id: string;
  upload_url: string;
  upload_headers: Record<string, string>;
  s3_key: string;
  expires_in: number;
  status: string;
}

export interface UploadCompleteResponse {
  session_id: string;
  interview_id: string;
  filename: string;
  file_path: string;
  s3_key: string;
  file_size_bytes: number;
  status: string;
  message: string;
}

export interface InterviewSummary {
  id: string;
  session_id: string;
  owner_id: string;
  candidate_id: string | null;
  candidate_name: string | null;
  job_role: string;
  experience_level: string;
  media_type: string;
  original_filename: string;
  file_size_bytes: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface InterviewListResponse {
  sessions: InterviewSummary[];
  count: number;
  total: number;
  page: number;
  page_size: number;
}

export interface CandidateCommunicationMetrics {
  speech_pace_wpm?: number | null;
  speaking_pace_wpm?: number | null;
  filler_rate_pct?: number | null;
  total_filler_words?: number | null;
  total_recording_duration_seconds?: number | null;
  speaking_duration_seconds?: number | null;
  pause_count?: number | null;
  avg_pause_duration_seconds?: number | null;
  vocabulary_ttr?: number | null;
}

export interface CandidateReleasedFeedback {
  report_id: string;
  version: number;
  generated_at: string;
  released_at?: string | null;
  overall_score?: number | null;
  recommended_for_role?: boolean | null;
  scores?: Record<string, number> | null;
  communication_metrics: CandidateCommunicationMetrics;
  strengths: string[];
  areas_for_improvement: string[];
  recommendations: string[];
  assessment_limitations: string[];
  advisory_notice: string;
  requires_human_review: boolean;
}

export interface CandidateInterviewDetailResponse {
  session_id: string;
  interview_id: string;
  job_role: string;
  experience_level: string;
  media_type: string;
  original_filename: string;
  file_size_bytes: number;
  status: string;
  created_at: string;
  updated_at: string;
  report_released: boolean;
  candidate_feedback: CandidateReleasedFeedback | null;
}

export interface SupportingEvidenceItem {
  claim: string;
  transcript_quote: string;
  metric_reference?: string | null;
}

export interface DetailedReportPayload {
  report_id?: string;
  session_id?: string;
  interview_id?: string;
  version?: number;
  generated_at?: string;
  release_status?: ReportReleaseStatus;
  released_at?: string | null;
  overall_score?: number;
  recommended_for_role?: boolean;
  summary?: {
    overall_score?: number;
    recommended?: boolean;
    speech_pace_wpm?: number | null;
    speaking_pace_wpm?: number | null;
    filler_rate_pct?: number | null;
    word_count?: number;
    duration_seconds?: number;
    assessment?: string;
    primary_emotion?: string;
  };
  scores?: Record<string, number>;
  technical_feedback?: {
    technical_assessment?: string;
    communication_feedback?: string;
    answer_relevance?: string;
  };
  strengths?: string[];
  weaknesses?: string[];
  improvement_tips?: string[];
  supporting_evidence?: SupportingEvidenceItem[];
  assessment_limitations?: string[];
  audio?: {
    pace_wpm?: number | null;
    speaking_pace_wpm?: number | null;
    filler_words?: {
      total_filler_words?: number;
      filler_rate_pct?: number;
      breakdown?: Record<string, number>;
    };
    pause_analysis?: {
      available?: boolean;
      pause_count?: number | null;
      avg_pause_duration_seconds?: number | null;
      reason?: string | null;
    };
    duration_sec?: number | null;
    speaking_duration_sec?: number | null;
  };
  audio_metrics?: Record<string, unknown>;
  emotion_profile?: {
    enabled?: boolean;
    primary_emotion?: string;
    confidence_signal?: string;
    contributes_to_score?: boolean;
  };
  model_metadata?: {
    gemini_model?: string;
    prompt_version?: string;
    rubric_version?: string;
    metrics_algorithm_version?: string;
    whisper_provider?: string;
    whisper_model?: string;
    latency_ms?: number | null;
  };
  requires_human_review?: boolean;
  advisory_notice?: string;
}

export interface InterviewDetailResponse extends InterviewSummary {
  candidate_email: string | null;
  s3_bucket: string;
  s3_key: string;
  content_type: string;
  file_sha256: string | null;
  latest_overall_score: number | null;
  latest_report: DetailedReportPayload | null;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
}

export interface TranscriptResponse {
  session_id: string;
  interview_id: string;
  language: string;
  provider: string;
  model_name: string;
  word_count: number;
  duration_seconds: number;
  is_silent: boolean;
  full_text: string;
  segments: TranscriptSegment[];
  created_at: string;
}

export interface ReportExportPdfUrlResponse {
  session_id: string;
  report_id: string;
  version: number;
  format: "pdf";
  filename: string;
  download_url: string;
  expires_in: number;
}

export interface MediaDownloadResponse {
  session_id: string;
  download_url: string;
  expires_in: number;
  filename: string;
  content_type: string;
}

export interface ReportReleaseRequest {
  reason?: string | null;
  include_scores?: boolean;
  approved_areas_for_improvement?: string[] | null;
  approved_recommendations?: string[] | null;
}

export interface ReportRevokeRequest {
  reason?: string | null;
}

export interface ReportReleaseResponse {
  session_id: string;
  report_id: string;
  version: number;
  release_status: ReportReleaseStatus;
  released_at: string | null;
  released_by: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  idempotent: boolean;
  candidate_feedback: CandidateReleasedFeedback | null;
  note: string | null;
}

export interface AnalyzeInterviewRequest {
  job_role?: string | null;
  experience_level?: ExperienceLevel | null;
  idempotency_key?: string | null;
}

export interface AnalyzeAcceptedResponse {
  task_id: string;
  session_id: string;
  status: string;
  progress: number;
  message: string;
}

export interface TaskStatusResponse {
  task_id: string;
  interview_id: string | null;
  session_id: string | null;
  task_type: string;
  status: string;
  current_stage: string | null;
  progress: number;
  progress_pct: number;
  attempt_count: number;
  max_attempts: number;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskRetryResponse {
  task_id: string;
  session_id: string | null;
  status: string;
  progress: number;
  attempt_count: number;
  message: string;
}

export interface AssignmentCreateRequest {
  user_id: string;
  assignment_role: string;
}

export interface AssignmentResponse {
  id: string;
  interview_id: string;
  user_id: string;
  assignment_role: string;
  assigned_by: string | null;
}

export interface ResumeUploadMatchResponse {
  resume_id: string;
  job_role: string;
  match_score: number;
  matched_skills: string[];
  missing_skills: string[];
  recommendations: string[];
  experience_fit?: string | null;
  summary?: string | null;
  s3_key: string;
  original_filename: string;
  created_at: string;
}

export interface ResumeAlignmentPayload {
  alignment_score: number;
  strengths_confirmed: string[];
  gaps_or_discrepancies: string[];
  follow_up_questions: string[];
  summary: string;
  assessment_limitations: string[];
  model_name?: string;
  prompt_version?: string;
  advisory_only?: boolean;
}

export interface ResumeMatchWithSessionResponse {
  session_id: string;
  resume_id: string;
  job_role: string;
  resume_interview_alignment: ResumeAlignmentPayload;
  s3_key: string;
  created_at: string;
}

export interface SendEmailRequest {
  session_id: string;
  to_email: string;
  candidate_name?: string | null;
  idempotency_key?: string | null;
}

export interface SendEmailAcceptedResponse {
  success: boolean;
  task_id: string;
  session_id: string;
  status: string;
  message: string;
}

export interface AuditLogItem {
  id: string;
  actor_id: string | null;
  actor_role: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  status: string;
  ip_address: string | null;
  request_id: string | null;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface AuditLogListResponse {
  items: AuditLogItem[];
  total: number;
  page: number;
  page_size: number;
}
