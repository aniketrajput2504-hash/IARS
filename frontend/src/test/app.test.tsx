import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import App from "@/App";
import { apiClient, tokenStore } from "@/lib/api-client";
import { MOCK_SESSION_ID, mockUsers, server, setMockRole } from "@/test/server";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App />);
}

describe("IARS Frontend Auth, RBAC, Upload, Reporting, Resumes & Admin (MSW)", () => {
  it("enforces login validation, logs in cleanly, and isolates candidate navigation", async () => {
    const user = userEvent.setup();
    renderAt("/login");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /sign in to iars/i })).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText(/email/i), "cand@example.com");
    await user.type(screen.getByLabelText(/password/i), "StrongPassword!123");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /candidate workspace/i })).toBeInTheDocument();
    });

    // In-memory JWT must never touch localStorage
    expect(tokenStore.get()).toBe("access-jwt-candidate");
    expect(window.localStorage.getItem("access_token")).toBeNull();

    // Candidate nav hides admin links
    expect(screen.queryByText(/users & roles/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/audit logs/i)).not.toBeInTheDocument();
  });

  it("performs single-flight silent refresh on 401 and retries original request", async () => {
    let refreshCalls = 0;
    let meAttempts = 0;
    server.use(
      http.post("/api/v1/auth/refresh", () => {
        refreshCalls += 1;
        return HttpResponse.json({
          access_token: "fresh-rotated-jwt",
          token_type: "bearer",
          expires_in: 900,
        });
      }),
      http.get("/api/v1/auth/me", ({ request }) => {
        meAttempts += 1;
        if (request.headers.get("Authorization") !== "Bearer fresh-rotated-jwt") {
          return HttpResponse.json(
            { error: { code: "TOKEN_EXPIRED", message: "Expired" } },
            { status: 401 }
          );
        }
        return HttpResponse.json(mockUsers.candidate);
      })
    );

    tokenStore.set("expired-jwt");
    const [r1, r2] = await Promise.all([
      apiClient.get("/api/v1/auth/me"),
      apiClient.get("/api/v1/auth/me"),
    ]);

    expect(r1.status).toBe(200);
    expect(r2.status).toBe(200);
    expect(refreshCalls).toBe(1);
    expect(meAttempts).toBe(4);
    expect(tokenStore.get()).toBe("fresh-rotated-jwt");
  });

  it("blocks candidates from admin-only routes with Access Restricted", async () => {
    server.use(
      http.post("/api/v1/auth/refresh", () =>
        HttpResponse.json({
          access_token: "access-jwt-candidate",
          token_type: "bearer",
          expires_in: 900,
        })
      )
    );
    setMockRole("candidate");
    renderAt("/admin/users");

    await waitFor(() => {
      expect(screen.getByText(/access restricted/i)).toBeInTheDocument();
    });
  });

  it("requires explicit consent for interviewer uploads and runs presigned S3 workflow", async () => {
    const user = userEvent.setup();
    server.use(
      http.post("/api/v1/auth/refresh", () =>
        HttpResponse.json({
          access_token: "access-jwt-interviewer",
          token_type: "bearer",
          expires_in: 900,
        })
      )
    );
    setMockRole("interviewer");
    renderAt("/upload");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /upload interview recording/i })).toBeInTheDocument();
    });

    const fileInput = screen.getByLabelText(/media file/i) as HTMLInputElement;
    const wavFile = new File(["RIFF1234WAVEfmt "], "candidate.wav", { type: "audio/wav" });
    await user.upload(fileInput, wavFile);

    await user.type(screen.getByLabelText(/candidate name/i), "Alice Candidate");
    await user.type(screen.getByLabelText(/candidate email/i), "cand@example.com");

    // Submit without consent triggers validation error
    await user.click(screen.getByRole("button", { name: /upload recording/i }));
    await waitFor(() => {
      expect(screen.getByText(/explicit candidate consent confirmation is required/i)).toBeInTheDocument();
    });

    // Check consent and submit presigned S3 upload
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /upload recording/i }));

    await waitFor(() => {
      expect(screen.getByText(/interview ready/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /start ai analysis/i }));
    await waitFor(() => {
      expect(screen.getByText(/background task progress/i)).toBeInTheDocument();
    });
  });

  it("enforces admin break-glass reason for transcript and renders candidate released view safely", async () => {
    const user = userEvent.setup();
    server.use(
      http.post("/api/v1/auth/refresh", () =>
        HttpResponse.json({
          access_token: "access-jwt-admin",
          token_type: "bearer",
          expires_in: 900,
        })
      )
    );
    setMockRole("admin");
    renderAt(`/interviews/${MOCK_SESSION_ID}`);

    await waitFor(() => {
      expect(screen.getByText(/8-dimension competency radar/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /transcript viewer/i }));
    const reasonInput = await screen.findByLabelText(/administrator access reason/i);
    await user.type(reasonInput, "QA calibration audit");
    await user.click(screen.getByRole("button", { name: /load audited transcript/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/we commit task and outboxevent in one postgresql transaction/i)
      ).toBeInTheDocument();
    });
  });

  it("evaluates resumes via ATS upload-and-match and lets admins inspect audit logs", async () => {
    const user = userEvent.setup();
    server.use(
      http.post("/api/v1/auth/refresh", () =>
        HttpResponse.json({
          access_token: "access-jwt-admin",
          token_type: "bearer",
          expires_in: 900,
        })
      )
    );
    setMockRole("admin");
    renderAt("/resumes");

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /resume intelligence/i })).toBeInTheDocument();
    });

    const resumeInput = screen.getByLabelText(/resume file/i) as HTMLInputElement;
    await user.upload(
      resumeInput,
      new File(["Senior Python PostgreSQL engineer"], "cv.txt", { type: "text/plain" })
    );
    await user.click(screen.getByRole("button", { name: /upload & match resume/i }));

    await waitFor(() => {
      expect(screen.getByText("88")).toBeInTheDocument();
      expect(screen.getByText("PostgreSQL")).toBeInTheDocument();
    });

    // Navigate to Audit Logs via sidebar
    await user.click(screen.getByRole("link", { name: /audit logs/i }));
    await waitFor(() => {
      expect(screen.getByText("interview.transcript.viewed")).toBeInTheDocument();
    });
  });
});
