import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const SCREENSHOT_DIR =
  process.env.E2E_SCREENSHOT_DIR ??
  "C:/Users/Aniket Patil/.gemini/antigravity/brain/f13d3c7b-9256-415a-b531-a15fc67ec0e8/screenshots";

const SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TASK_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

function attachErrorListeners(page: Page) {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const failedRequests: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(String(err));
  });
  page.on("requestfailed", (req) => {
    failedRequests.push(`${req.method()} ${req.url()} (${req.failure()?.errorText ?? "failed"})`);
  });

  return { consoleErrors, pageErrors, failedRequests };
}

async function setupMockBackend(page: Page, initialRole: "candidate" | "interviewer" | "admin") {
  let activeRole = initialRole;
  let signedIn = false;

  const users = {
    candidate: {
      id: "11111111-1111-4111-8111-111111111111",
      email: "cand@example.com",
      full_name: "Alice Candidate",
      role: "candidate",
      is_active: true,
      last_login_at: null,
      created_at: "2026-12-13T10:00:00Z",
    },
    interviewer: {
      id: "22222222-2222-4222-8222-222222222222",
      email: "int@example.com",
      full_name: "Bob Interviewer",
      role: "interviewer",
      is_active: true,
      last_login_at: null,
      created_at: "2026-12-13T10:00:00Z",
    },
    admin: {
      id: "33333333-3333-4333-8333-333333333333",
      email: "admin@example.com",
      full_name: "Carol Admin",
      role: "admin",
      is_active: true,
      last_login_at: null,
      created_at: "2026-12-13T10:00:00Z",
    },
  };

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();

    if (url.endsWith("/api/v1/health")) {
      return route.fulfill({
        json: { status: "healthy", version: "2.0.0", checks: { postgres: "ok", redis: "ok" } },
      });
    }
    if (url.endsWith("/api/v1/auth/refresh")) {
      if (!signedIn) {
        return route.fulfill({
          status: 401,
          json: { error: { code: "TOKEN_MISSING", message: "No cookie" } },
        });
      }
      return route.fulfill({
        json: { access_token: `e2e-jwt-${activeRole}`, token_type: "bearer", expires_in: 900 },
      });
    }
    if (url.endsWith("/api/v1/auth/login") && method === "POST") {
      const body = req.postDataJSON() as { email?: string };
      if (body.email === users.admin.email) activeRole = "admin";
      else if (body.email === users.interviewer.email) activeRole = "interviewer";
      else activeRole = "candidate";
      signedIn = true;
      return route.fulfill({
        json: {
          access_token: `e2e-jwt-${activeRole}`,
          token_type: "bearer",
          expires_in: 900,
          user: users[activeRole],
        },
      });
    }
    if (url.endsWith("/api/v1/auth/me")) {
      return route.fulfill({ json: users[activeRole] });
    }
    if (url.endsWith("/api/v1/auth/logout")) {
      signedIn = false;
      return route.fulfill({ status: 204 });
    }
    if (url.includes("/api/v1/interviews?") || url.endsWith("/api/v1/interviews")) {
      return route.fulfill({
        json: {
          sessions: [
            {
              id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
              session_id: SESSION_ID,
              owner_id: users.interviewer.id,
              candidate_id: users.candidate.id,
              candidate_name: "Alice Candidate",
              job_role: "Senior Backend Engineer",
              experience_level: "senior",
              media_type: "audio",
              original_filename: "system_design_screen.wav",
              file_size_bytes: 5242880,
              status: "completed",
              created_at: "2026-12-13T10:00:00Z",
              updated_at: "2026-12-13T10:08:00Z",
            },
          ],
          count: 1,
          total: 1,
          page: 1,
          page_size: 10,
        },
      });
    }
    if (url.endsWith(`/api/v1/interviews/${SESSION_ID}`)) {
      if (activeRole === "candidate") {
        return route.fulfill({
          json: {
            session_id: SESSION_ID,
            interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            job_role: "Senior Backend Engineer",
            experience_level: "senior",
            media_type: "audio",
            original_filename: "system_design_screen.wav",
            file_size_bytes: 5242880,
            status: "completed",
            created_at: "2026-12-13T10:00:00Z",
            updated_at: "2026-12-13T10:08:00Z",
            report_released: true,
            candidate_feedback: {
              report_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
              version: 1,
              generated_at: "2026-12-13T10:05:00Z",
              released_at: "2026-12-13T10:10:00Z",
              overall_score: 86,
              recommended_for_role: true,
              scores: {
                communication_clarity: 9,
                technical_knowledge: 9,
                problem_solving: 8,
                relevance_of_answers: 9,
              },
              communication_metrics: {
                speaking_pace_wpm: 142,
                filler_rate_pct: 1.4,
                speaking_duration_seconds: 185,
              },
              strengths: ["Clear transactional outbox explanation", "Strong PostgreSQL indexing rigor"],
              areas_for_improvement: ["Quantify queue backpressure limits"],
              recommendations: ["Share latency percentile targets during system walkthroughs"],
              assessment_limitations: ["Audio-only screen without whiteboard coding"],
              advisory_notice: "AI-generated assessment is advisory feedback requiring human review.",
              requires_human_review: true,
            },
          },
        });
      }
      return route.fulfill({
        json: {
          id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          session_id: SESSION_ID,
          owner_id: users.interviewer.id,
          candidate_id: users.candidate.id,
          candidate_name: "Alice Candidate",
          candidate_email: "cand@example.com",
          job_role: "Senior Backend Engineer",
          experience_level: "senior",
          media_type: "audio",
          original_filename: "system_design_screen.wav",
          file_size_bytes: 5242880,
          status: "completed",
          s3_bucket: "iars-dev-media",
          s3_key: "interviews/2026/12/sample.wav",
          content_type: "audio/wav",
          file_sha256: "abc123",
          latest_overall_score: 86,
          created_at: "2026-12-13T10:00:00Z",
          updated_at: "2026-12-13T10:08:00Z",
          latest_report: {
            report_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            version: 1,
            release_status: "released",
            overall_score: 86,
            recommended_for_role: true,
            scores: {
              communication_clarity: 9,
              technical_knowledge: 9,
              problem_solving: 8,
              confidence: 8,
              cultural_fit: 9,
              leadership_potential: 8,
              conciseness: 8,
              relevance_of_answers: 9,
            },
            technical_feedback: {
              technical_assessment: "Strong mastery of PostgreSQL transactions and idempotent Celery workers.",
              communication_feedback: "Well-paced delivery with concise architectural framing.",
              answer_relevance: "Directly addressed distributed consistency requirements.",
            },
            strengths: ["Clear transactional outbox explanation", "Strong PostgreSQL indexing rigor"],
            weaknesses: ["Could detail DLQ alert thresholds"],
            improvement_tips: ["Discuss Redis failover behavior explicitly"],
            supporting_evidence: [
              {
                claim: "Understands atomic outbox commits",
                transcript_quote: "We commit Task and OutboxEvent together inside PostgreSQL.",
              },
            ],
            assessment_limitations: ["Single 3-minute audio segment"],
            audio: {
              pace_wpm: 138,
              speaking_pace_wpm: 142,
              filler_words: { total_filler_words: 3, filler_rate_pct: 1.4 },
              pause_analysis: { available: true, pause_count: 5, avg_pause_duration_seconds: 0.7 },
              duration_sec: 210,
            },
            model_metadata: {
              gemini_model: "gemini-2.5-flash",
              whisper_model: "whisper-large-v3",
              prompt_version: "v1.0",
              rubric_version: "rubric-v1.0",
            },
            requires_human_review: true,
            advisory_notice: "AI-generated assessment is advisory feedback requiring human review.",
          },
        },
      });
    }
    if (url.includes(`/api/v1/interviews/${SESSION_ID}/transcript`)) {
      return route.fulfill({
        json: {
          session_id: SESSION_ID,
          interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          language: "en",
          provider: "groq",
          model_name: "whisper-large-v3",
          word_count: 24,
          duration_seconds: 210,
          is_silent: false,
          full_text: "We commit Task and OutboxEvent together inside PostgreSQL before publishing to Redis.",
          segments: [
            {
              start: 0,
              end: 9,
              text: "We commit Task and OutboxEvent together inside PostgreSQL before publishing to Redis.",
            },
          ],
          created_at: "2026-12-13T10:03:00Z",
        },
      });
    }
    if (url.endsWith("/api/v1/resumes/upload-and-match")) {
      return route.fulfill({
        json: {
          resume_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
          job_role: "Senior Backend Engineer",
          match_score: 89,
          matched_skills: ["Python", "FastAPI", "PostgreSQL", "Celery"],
          missing_skills: ["Terraform"],
          recommendations: ["Add concrete cloud deployment SLO metrics"],
          experience_fit: "strong",
          summary: "Strong backend alignment across Python APIs and distributed task queues.",
          s3_key: "resumes/2026/12/u/r.txt",
          original_filename: "alice_cv.txt",
          created_at: "2026-12-13T10:15:00Z",
        },
      });
    }
    if (url.includes("/api/v1/users")) {
      return route.fulfill({
        json: {
          items: [users.candidate, users.interviewer, users.admin],
          total: 3,
          page: 1,
          page_size: 15,
        },
      });
    }
    if (url.includes("/api/v1/audit-logs")) {
      return route.fulfill({
        json: {
          items: [
            {
              id: "ffffffff-ffff-4fff-8fff-ffffffffffff",
              actor_id: users.admin.id,
              actor_role: "admin",
              action: "interview.transcript.viewed",
              resource_type: "transcript",
              resource_id: SESSION_ID,
              status: "success",
              ip_address: "127.0.0.1",
              request_id: "req_demo_01",
              details_json: { access_reason: "QA calibration audit" },
              created_at: "2026-12-13T10:20:00Z",
            },
            {
              id: "eeeeeeee-ffff-4fff-8fff-ffffffffffff",
              actor_id: users.interviewer.id,
              actor_role: "interviewer",
              action: "interview.report.released",
              resource_type: "report",
              resource_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
              status: "success",
              ip_address: "127.0.0.1",
              request_id: "req_demo_02",
              details_json: { session_id: SESSION_ID, include_scores: true },
              created_at: "2026-12-13T10:10:00Z",
            },
          ],
          total: 2,
          page: 1,
          page_size: 20,
        },
      });
    }
    if (url.endsWith(`/api/v1/tasks/${TASK_ID}`)) {
      return route.fulfill({
        json: {
          task_id: TASK_ID,
          interview_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          session_id: SESSION_ID,
          task_type: "interview_analysis",
          status: "completed",
          current_stage: "completed",
          progress: 100,
          progress_pct: 100,
          attempt_count: 1,
          max_attempts: 3,
          error_message: null,
          started_at: "2026-12-13T10:01:00Z",
          completed_at: "2026-12-13T10:04:00Z",
          created_at: "2026-12-13T10:00:30Z",
          updated_at: "2026-12-13T10:04:00Z",
        },
      });
    }
    return route.fulfill({ status: 404, json: { error: { code: "NOT_FOUND", message: "Stub" } } });
  });
}

test.describe("IARS Frontend E2E & Visual/Responsive Verification (Mocked API Intercepts)", () => {
  test("captures all major pages, verifies token storage isolation, console cleanliness, and responsive viewports", async ({
    page,
  }) => {
    const errors = attachErrorListeners(page);
    await setupMockBackend(page, "candidate");

    // 1. Login & Register pages (Desktop 1280x800)
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/login");
    await expect(page.getByRole("heading", { name: "Sign in to IARS" })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "01_login.png"),
      fullPage: true,
    });

    await page.getByRole("link", { name: "Create candidate account" }).click();
    await expect(page.getByRole("heading", { name: "Create Candidate Account" })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "02_register.png"),
      fullPage: true,
    });

    // 2. Candidate Dashboard & Released Feedback Detail
    await page.goto("/login");
    await page.getByLabel("Email").fill("cand@example.com");
    await page.getByLabel("Password").fill("StrongPassword!123");
    await page.getByRole("button", { name: "Sign in" }).click();

    await expect(page.getByRole("heading", { name: "Candidate Workspace" })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "03_candidate_dashboard.png"),
      fullPage: true,
    });

    // Security check: zero tokens in localStorage or sessionStorage
    const storageSnapshot = await page.evaluate(() => ({
      localKeys: Object.keys(window.localStorage),
      sessionKeys: Object.keys(window.sessionStorage),
      localValues: JSON.stringify(window.localStorage),
    }));
    expect(storageSnapshot.localValues).not.toContain("e2e-jwt");
    expect(storageSnapshot.sessionKeys).toHaveLength(0);

    await page.getByRole("link", { name: "Senior Backend Engineer" }).click();
    await expect(page.getByText("Released Candidate Feedback")).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "04_candidate_feedback.png"),
      fullPage: true,
    });

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { name: "Sign in to IARS" })).toBeVisible();

    // 3. Admin/Staff Views: Dashboard, Upload, Detailed Report (Recharts + Transcript), Resumes, Users, Assignments, Audit Logs
    await page.getByLabel("Email").fill("admin@example.com");
    await page.getByLabel("Password").fill("StrongPassword!123");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { name: "Admin Operations Dashboard" })).toBeVisible();

    // Interview Detail + Recharts
    await page.getByRole("link", { name: "Senior Backend Engineer" }).click();
    await expect(page.getByText("8-Dimension Competency Radar")).toBeVisible();
    await page.waitForTimeout(300);
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "05_staff_report_charts.png"),
      fullPage: true,
    });

    // Transcript tab with admin break-glass reason
    await page.getByRole("button", { name: "Transcript Viewer" }).click();
    await page.getByLabel(/Administrator Access Reason/i).fill("QA calibration audit");
    await page.getByRole("button", { name: "Load Audited Transcript" }).click();
    await expect(page.getByText(/commit Task and OutboxEvent/i)).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "06_transcript_viewer.png"),
      fullPage: true,
    });

    // Upload page
    await page.getByRole("link", { name: "Upload Interview" }).click();
    await expect(page.getByRole("heading", { name: "Upload Interview Recording" })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "07_upload_wizard.png"),
      fullPage: true,
    });

    // Resume Matcher page + result
    await page.getByRole("link", { name: "Resume Matcher" }).click();
    await expect(page.getByRole("heading", { name: "Resume Intelligence" })).toBeVisible();
    await page.setInputFiles("#ats-resume-file", {
      name: "alice_cv.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Python FastAPI PostgreSQL Celery developer"),
    });
    await page.getByRole("button", { name: "Upload & Match Resume" }).click();
    await expect(page.getByText("89/100", { exact: true })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "08_resume_matcher.png"),
      fullPage: true,
    });

    // Admin Users, Assignments & Audit Logs
    await page.getByRole("link", { name: "Users & Roles" }).click();
    await expect(page.getByRole("heading", { name: /User & Role Management/i })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "09_admin_users.png"),
      fullPage: true,
    });

    await page.getByRole("link", { name: "Assignments" }).click();
    await expect(page.getByRole("heading", { name: "Interview Assignments" })).toBeVisible();

    await page.getByRole("link", { name: "Audit Logs" }).click();
    await expect(page.getByRole("heading", { name: "Security Audit Logs" })).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "10_admin_audit_logs.png"),
      fullPage: true,
    });

    // 4. Responsive checks: Tablet (768x1024) & Mobile (390x844)
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Admin Operations Dashboard" })).toBeVisible();
    const tabletOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    );
    expect(tabletOverflow).toBe(false);
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "11_tablet_dashboard.png"),
      fullPage: true,
    });

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/dashboard");
    await expect(page.getByRole("button", { name: "Open navigation menu" })).toBeVisible();
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    );
    expect(mobileOverflow).toBe(false);
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "12_mobile_dashboard.png"),
      fullPage: true,
    });

    // Initial unauthenticated visit triggers one expected 401 from silent cookie probe on /auth/refresh.
    const unexpectedConsoleErrors = errors.consoleErrors.filter(
      (msg) => !msg.includes("401 (Unauthorized)")
    );
    expect(unexpectedConsoleErrors).toEqual([]);
    expect(errors.pageErrors).toEqual([]);
    expect(errors.failedRequests).toEqual([]);
  });
});
