import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

export const mockUsers = {
  candidate: {
    id: "11111111-1111-4111-8111-111111111111",
    email: "cand@example.com",
    full_name: "Alice Candidate",
    role: "candidate" as const,
    is_active: true,
    last_login_at: null,
    created_at: "2026-12-13T10:00:00Z",
  },
  interviewer: {
    id: "22222222-2222-4222-8222-222222222222",
    email: "int@example.com",
    full_name: "Bob Interviewer",
    role: "interviewer" as const,
    is_active: true,
    last_login_at: null,
    created_at: "2026-12-13T10:00:00Z",
  },
  admin: {
    id: "33333333-3333-4333-8333-333333333333",
    email: "admin@example.com",
    full_name: "Carol Admin",
    role: "admin" as const,
    is_active: true,
    last_login_at: null,
    created_at: "2026-12-13T10:00:00Z",
  },
};

export const MOCK_SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
export const MOCK_TASK_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

export let currentRole: "candidate" | "interviewer" | "admin" = "candidate";
export function setMockRole(role: "candidate" | "interviewer" | "admin") {
  currentRole = role;
}

export const handlers = [
  http.get("/api/v1/health", () =>
    HttpResponse.json({
      status: "healthy",
      version: "2.0.0",
      checks: { postgres: "ok", redis: "ok", s3: "ok" },
    })
  ),

  http.post("/api/v1/auth/refresh", () =>
    HttpResponse.json(
      { error: { code: "TOKEN_MISSING", message: "No cookie", details: null } },
      { status: 401 }
    )
  ),

  http.post("/api/v1/auth/register", async ({ request }) => {
    const body = (await request.json()) as { email: string; full_name: string };
    return HttpResponse.json(
      {
        id: mockUsers.candidate.id,
        email: body.email,
        full_name: body.full_name,
        role: "candidate",
        is_active: true,
      },
      { status: 201 }
    );
  }),

  http.post("/api/v1/auth/login", async ({ request }) => {
    const body = (await request.json()) as { email: string };
    const matched =
      Object.values(mockUsers).find((u) => u.email === body.email) ?? mockUsers[currentRole];
    currentRole = matched.role;
    return HttpResponse.json({
      access_token: `access-jwt-${matched.role}`,
      token_type: "bearer",
      expires_in: 900,
      user: matched,
    });
  }),

  http.post("/api/v1/auth/logout", () => new HttpResponse(null, { status: 204 })),

  http.get("/api/v1/auth/me", () => HttpResponse.json(mockUsers[currentRole])),

  http.get("/api/v1/interviews", () =>
    HttpResponse.json({
      sessions: [
        {
          id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          session_id: MOCK_SESSION_ID,
          owner_id: mockUsers.interviewer.id,
          candidate_id: mockUsers.candidate.id,
          candidate_name: "Alice Candidate",
          job_role: "Backend Engineer",
          experience_level: "senior",
          media_type: "audio",
          original_filename: "backend_screen.wav",
          file_size_bytes: 204800,
          status: "completed",
          created_at: "2026-12-13T12:00:00Z",
          updated_at: "2026-12-13T12:05:00Z",
        },
      ],
      count: 1,
      total: 1,
      page: 1,
      page_size: 10,
    })
  ),

  http.get(`/api/v1/interviews/${MOCK_SESSION_ID}`, () => {
    if (currentRole === "candidate") {
      return HttpResponse.json({
        session_id: MOCK_SESSION_ID,
        interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        job_role: "Backend Engineer",
        experience_level: "senior",
        media_type: "audio",
        original_filename: "backend_screen.wav",
        file_size_bytes: 204800,
        status: "completed",
        created_at: "2026-12-13T12:00:00Z",
        updated_at: "2026-12-13T12:05:00Z",
        report_released: true,
        candidate_feedback: {
          report_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
          version: 1,
          generated_at: "2026-12-13T12:05:00Z",
          released_at: "2026-12-13T12:10:00Z",
          overall_score: 86,
          recommended_for_role: true,
          scores: { communication_clarity: 9, technical_knowledge: 8 },
          communication_metrics: {
            speaking_pace_wpm: 142,
            filler_rate_pct: 1.5,
            speaking_duration_seconds: 120,
          },
          strengths: ["Clear explanation of transactional outbox"],
          areas_for_improvement: ["Add query indexing specifics"],
          recommendations: ["Share latency benchmarks"],
          assessment_limitations: ["Single audio sample"],
          advisory_notice: "Advisory AI feedback requiring human review.",
          requires_human_review: true,
        },
      });
    }

    return HttpResponse.json({
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      session_id: MOCK_SESSION_ID,
      owner_id: mockUsers.interviewer.id,
      candidate_id: mockUsers.candidate.id,
      candidate_name: "Alice Candidate",
      candidate_email: "cand@example.com",
      job_role: "Backend Engineer",
      experience_level: "senior",
      media_type: "audio",
      original_filename: "backend_screen.wav",
      file_size_bytes: 204800,
      status: "completed",
      s3_bucket: "iars-dev-media",
      s3_key: "interviews/2026/12/sample.wav",
      content_type: "audio/wav",
      file_sha256: "abc",
      latest_overall_score: 86,
      created_at: "2026-12-13T12:00:00Z",
      updated_at: "2026-12-13T12:05:00Z",
      latest_report: {
        report_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
        version: 1,
        release_status: "released",
        overall_score: 86,
        recommended_for_role: true,
        scores: {
          communication_clarity: 9,
          technical_knowledge: 8,
          problem_solving: 9,
          confidence: 8,
          cultural_fit: 9,
          leadership_potential: 8,
          conciseness: 8,
          relevance_of_answers: 9,
        },
        strengths: ["Clear explanation of transactional outbox"],
        weaknesses: ["Could detail index cardinality tradeoffs"],
        improvement_tips: ["Discuss partition pruning"],
        supporting_evidence: [
          {
            claim: "Understands outbox atomicity",
            transcript_quote: "We commit Task and OutboxEvent in one PostgreSQL transaction.",
          },
        ],
        assessment_limitations: ["Single audio sample"],
        audio: {
          pace_wpm: 140,
          speaking_pace_wpm: 142,
          filler_words: { total_filler_words: 2, filler_rate_pct: 1.5 },
          pause_analysis: { available: true, pause_count: 4, avg_pause_duration_seconds: 0.7 },
          duration_sec: 140,
        },
        model_metadata: {
          gemini_model: "gemini-2.5-flash",
          whisper_model: "whisper-large-v3",
          prompt_version: "v1.0",
          rubric_version: "rubric-v1.0",
        },
        requires_human_review: true,
        advisory_notice: "Advisory AI feedback requiring human review.",
      },
    });
  }),

  http.get(`/api/v1/interviews/${MOCK_SESSION_ID}/transcript`, ({ request }) => {
    const url = new URL(request.url);
    const reason = url.searchParams.get("reason") || request.headers.get("X-Access-Reason") || "";
    if (currentRole === "admin" && reason.trim().length < 5) {
      return HttpResponse.json(
        {
          error: {
            code: "EXPLICIT_ACCESS_REASON_REQUIRED",
            message: "Administrator access requires an explicit access reason (>= 5 characters).",
            details: null,
          },
        },
        { status: 403 }
      );
    }
    return HttpResponse.json({
      session_id: MOCK_SESSION_ID,
      interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      language: "en",
      provider: "groq",
      model_name: "whisper-large-v3",
      word_count: 10,
      duration_seconds: 140,
      is_silent: false,
      full_text: "We commit Task and OutboxEvent in one PostgreSQL transaction.",
      segments: [
        {
          start: 0,
          end: 6,
          text: "We commit Task and OutboxEvent in one PostgreSQL transaction.",
        },
      ],
      created_at: "2026-12-13T12:03:00Z",
    });
  }),

  http.post("/api/v1/interviews/presign", async () =>
    HttpResponse.json(
      {
        session_id: MOCK_SESSION_ID,
        interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        upload_url: "https://minio.local/presigned-put",
        upload_headers: { "Content-Type": "audio/wav" },
        s3_key: "interviews/2026/12/sample.wav",
        expires_in: 900,
        status: "pending_upload",
      },
      { status: 201 }
    )
  ),

  http.put("https://minio.local/presigned-put", () => new HttpResponse(null, { status: 200 })),

  http.post("/api/v1/interviews/upload", () =>
    HttpResponse.json({
      session_id: MOCK_SESSION_ID,
      interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      filename: "sample.wav",
      file_path: "s3://iars/sample.wav",
      s3_key: "interviews/2026/12/sample.wav",
      file_size_bytes: 1024,
      status: "uploaded",
      message: "Upload verified and ready for analysis.",
    })
  ),

  http.post(`/api/v1/interviews/${MOCK_SESSION_ID}/analyze`, () =>
    HttpResponse.json(
      {
        task_id: MOCK_TASK_ID,
        session_id: MOCK_SESSION_ID,
        status: "queued",
        progress: 0,
        message: `Analysis queued. Poll /api/v1/tasks/${MOCK_TASK_ID}.`,
      },
      { status: 202 }
    )
  ),

  http.get(`/api/v1/tasks/${MOCK_TASK_ID}`, () =>
    HttpResponse.json({
      task_id: MOCK_TASK_ID,
      interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      session_id: MOCK_SESSION_ID,
      task_type: "interview_analysis",
      status: "completed",
      current_stage: "completed",
      progress: 100,
      progress_pct: 100,
      attempt_count: 1,
      max_attempts: 3,
      error_message: null,
      started_at: "2026-12-13T12:01:00Z",
      completed_at: "2026-12-13T12:04:00Z",
      created_at: "2026-12-13T12:00:30Z",
      updated_at: "2026-12-13T12:04:00Z",
    })
  ),

  http.post(`/api/v1/email/send`, () =>
    HttpResponse.json(
      {
        success: true,
        task_id: MOCK_TASK_ID,
        session_id: MOCK_SESSION_ID,
        status: "queued",
        message: "Email delivery queued for cand@example.com",
      },
      { status: 202 }
    )
  ),

  http.post("/api/v1/resumes/upload-and-match", () =>
    HttpResponse.json({
      resume_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
      job_role: "Backend Engineer",
      match_score: 88,
      matched_skills: ["Python", "PostgreSQL"],
      missing_skills: ["Terraform"],
      recommendations: ["Highlight cloud automation"],
      experience_fit: "strong",
      summary: "Strong backend profile.",
      s3_key: "resumes/2026/12/u/r.txt",
      original_filename: "cv.txt",
      created_at: "2026-12-13T12:15:00Z",
    })
  ),

  http.get("/api/v1/users", () =>
    HttpResponse.json({
      items: [mockUsers.candidate, mockUsers.interviewer, mockUsers.admin],
      total: 3,
      page: 1,
      page_size: 15,
    })
  ),

  http.get("/api/v1/audit-logs", () =>
    HttpResponse.json({
      items: [
        {
          id: "ffffffff-ffff-4fff-8fff-ffffffffffff",
          actor_id: mockUsers.admin.id,
          actor_role: "admin",
          action: "interview.transcript.viewed",
          resource_type: "transcript",
          resource_id: MOCK_SESSION_ID,
          status: "success",
          ip_address: "127.0.0.1",
          request_id: "req_123",
          details_json: { access_reason: "QA calibration review" },
          created_at: "2026-12-13T12:20:00Z",
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
    })
  ),
];

export const server = setupServer(...handlers);
