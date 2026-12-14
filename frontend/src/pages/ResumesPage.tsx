import * as React from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CheckCircle2,
  FileText,
  HelpCircle,
  Loader2,
  Sparkles,
  Upload,
  XCircle,
} from "lucide-react";
import { useSearchParams } from "react-router-dom";

import { interviewsApi, resumesApi } from "@/api/endpoints";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorBanner } from "@/components/ui/feedback";
import { Input, Label, Select, Textarea } from "@/components/ui/form-controls";
import { useAuth } from "@/context/AuthContext";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import { cn, formatBytes } from "@/lib/utils";
import type { ResumeMatchWithSessionResponse, ResumeUploadMatchResponse } from "@/types/api";

const ALLOWED_RESUME_EXTS = [".pdf", ".docx", ".txt"];
const MAX_RESUME_BYTES = 10 * 1024 * 1024;

function validateResumeFile(file: File | null): string | null {
  if (!file) return "Please choose a .pdf, .docx, or .txt resume file.";
  const lower = file.name.toLowerCase();
  if (!ALLOWED_RESUME_EXTS.some((ext) => lower.endsWith(ext))) {
    return "Unsupported resume format. Allowed: .pdf, .docx, .txt";
  }
  if (file.size <= 0) return "Selected resume file is empty.";
  if (file.size > MAX_RESUME_BYTES) return "Resume exceeds the 10 MiB maximum limit.";
  return null;
}

export function ResumesPage() {
  const { user } = useAuth();
  const { notify } = useToast();
  const [searchParams] = useSearchParams();
  const canAlignWithSession = user?.role === "admin" || user?.role === "interviewer";

  const initialSessionId = searchParams.get("session_id") ?? "";
  const initialRole = searchParams.get("job_role") ?? "Software Engineer";

  const [mode, setMode] = React.useState<"ats" | "session">(
    canAlignWithSession && initialSessionId ? "session" : "ats"
  );

  // ATS State
  const [atsFile, setAtsFile] = React.useState<File | null>(null);
  const [atsJobRole, setAtsJobRole] = React.useState(initialRole);
  const [atsJobDesc, setAtsJobDesc] = React.useState("");
  const [atsResult, setAtsResult] = React.useState<ResumeUploadMatchResponse | null>(null);
  const [atsError, setAtsError] = React.useState<string | null>(null);

  // Session Alignment State
  const [sessionFile, setSessionFile] = React.useState<File | null>(null);
  const [selectedSessionId, setSelectedSessionId] = React.useState(initialSessionId);
  const [sessionJobRole, setSessionJobRole] = React.useState(initialRole);
  const [alignResult, setAlignResult] = React.useState<ResumeMatchWithSessionResponse | null>(null);
  const [alignError, setAlignError] = React.useState<string | null>(null);

  const completedSessionsQuery = useQuery({
    queryKey: ["completed-interviews-for-resume"],
    queryFn: () => interviewsApi.list({ status: "completed", page: 1, page_size: 50 }),
    enabled: canAlignWithSession,
  });

  const atsMutation = useMutation({
    mutationFn: async () => {
      const err = validateResumeFile(atsFile);
      if (err || !atsFile) throw new Error(err || "Missing resume file.");
      if (!atsJobRole.trim()) throw new Error("Job role is required.");
      const form = new FormData();
      form.append("file", atsFile);
      form.append("job_role", atsJobRole.trim());
      form.append("job_description", atsJobDesc.trim());
      return resumesApi.uploadAndMatch(form);
    },
    onSuccess: (res) => {
      setAtsError(null);
      setAtsResult(res);
      notify({
        title: "ATS evaluation completed",
        description: `Match score: ${res.match_score}/100`,
        variant: "success",
      });
    },
    onError: (err) => {
      setAtsError(extractApiError(err).message);
    },
  });

  const sessionMutation = useMutation({
    mutationFn: async () => {
      const err = validateResumeFile(sessionFile);
      if (err || !sessionFile) throw new Error(err || "Missing resume file.");
      if (!selectedSessionId.trim()) throw new Error("Please select an interview session.");
      const form = new FormData();
      form.append("resume_file", sessionFile);
      form.append("session_id", selectedSessionId.trim());
      if (sessionJobRole.trim()) form.append("job_role", sessionJobRole.trim());
      return resumesApi.matchWithSession(form);
    },
    onSuccess: (res) => {
      setAlignError(null);
      setAlignResult(res);
      notify({
        title: "Session alignment completed",
        description: `Alignment score: ${res.resume_interview_alignment.alignment_score}/100`,
        variant: "success",
      });
    },
    onError: (err) => {
      setAlignError(extractApiError(err).message);
    },
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Resume Intelligence</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Evaluate resumes against target job descriptions or cross-reference candidate claims
          against completed interview transcripts (PDF, DOCX, TXT up to 10 MiB).
        </p>
      </div>

      {canAlignWithSession ? (
        <div className="flex gap-1 border-b border-border">
          <button
            type="button"
            onClick={() => setMode("ats")}
            className={cn(
              "border-b-2 px-4 py-2 text-sm font-medium transition-colors",
              mode === "ats"
                ? "border-primary text-primary"
                : "border-transparent text-muted-foreground hover:text-foreground"
            )}
          >
            Role ATS Match
          </button>
          <button
            type="button"
            onClick={() => setMode("session")}
            className={cn(
              "border-b-2 px-4 py-2 text-sm font-medium transition-colors",
              mode === "session"
                ? "border-primary text-primary"
                : "border-transparent text-muted-foreground hover:text-foreground"
            )}
          >
            Session Transcript Alignment
          </button>
        </div>
      ) : null}

      {mode === "ats" ? (
        <div className="grid gap-6 lg:grid-cols-5">
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Upload Resume &amp; Target Role</CardTitle>
              <CardDescription>
                Files are stored privately in S3 and evaluated using structured Gemini prompts.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {atsError ? <ErrorBanner message={atsError} /> : null}
              <div className="space-y-1.5">
                <Label htmlFor="ats-resume-file">Resume File (.pdf, .docx, .txt)</Label>
                <Input
                  id="ats-resume-file"
                  type="file"
                  accept=".pdf,.docx,.txt"
                  onChange={(e) => {
                    setAtsError(null);
                    setAtsFile(e.target.files?.[0] ?? null);
                  }}
                />
                {atsFile ? (
                  <p className="text-xs text-muted-foreground">
                    {atsFile.name} ({formatBytes(atsFile.size)})
                  </p>
                ) : null}
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="ats-job-role">Target Job Role</Label>
                <Input
                  id="ats-job-role"
                  value={atsJobRole}
                  onChange={(e) => setAtsJobRole(e.target.value)}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="ats-job-desc">Job Description (Optional)</Label>
                <Textarea
                  id="ats-job-desc"
                  placeholder="Paste key technical requirements and qualifications..."
                  value={atsJobDesc}
                  onChange={(e) => setAtsJobDesc(e.target.value)}
                />
              </div>

              <Button
                className="w-full"
                disabled={atsMutation.isPending}
                onClick={() => atsMutation.mutate()}
              >
                {atsMutation.isPending ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Evaluating Resume...
                  </>
                ) : (
                  <>
                    <Upload className="h-4 w-4" />
                    Upload &amp; Match Resume
                  </>
                )}
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-3">
            <CardHeader>
              <CardTitle className="text-base">ATS Match Analysis</CardTitle>
              <CardDescription>Advisory fit score and skill gap recommendations</CardDescription>
            </CardHeader>
            <CardContent>
              {!atsResult ? (
                <div className="flex flex-col items-center justify-center py-12 text-center text-sm text-muted-foreground">
                  <FileText className="mb-2 h-8 w-8 opacity-50" />
                  Submit a resume to inspect ATS match scoring and recommendations.
                </div>
              ) : (
                <div className="space-y-5">
                  <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-border bg-muted/30 p-4">
                    <div>
                      <p className="text-xs text-muted-foreground">Target Role: {atsResult.job_role}</p>
                      <p className="mt-1 text-3xl font-semibold">
                        {atsResult.match_score}
                        <span className="text-sm font-normal text-muted-foreground">/100</span>
                      </p>
                    </div>
                    {atsResult.experience_fit ? (
                      <Badge variant="default" className="capitalize">
                        Experience fit: {atsResult.experience_fit}
                      </Badge>
                    ) : null}
                  </div>

                  {atsResult.summary ? (
                    <p className="text-sm leading-relaxed">{atsResult.summary}</p>
                  ) : null}

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <h4 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Matched Skills
                      </h4>
                      <div className="flex flex-wrap gap-1.5">
                        {atsResult.matched_skills.map((skill, idx) => (
                          <Badge key={idx} variant="success">
                            {skill}
                          </Badge>
                        ))}
                      </div>
                    </div>
                    <div>
                      <h4 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-400">
                        <XCircle className="h-3.5 w-3.5" />
                        Missing / Unclear Skills
                      </h4>
                      <div className="flex flex-wrap gap-1.5">
                        {atsResult.missing_skills.map((skill, idx) => (
                          <Badge key={idx} variant="warning">
                            {skill}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  </div>

                  <div>
                    <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      Recommendations
                    </h4>
                    <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                      {atsResult.recommendations.map((rec, idx) => (
                        <li key={idx}>{rec}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-5">
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Align Resume with Interview Transcript</CardTitle>
              <CardDescription>
                Requires an interview session with a completed transcript.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {alignError ? <ErrorBanner message={alignError} /> : null}
              <div className="space-y-1.5">
                <Label htmlFor="align-session-select">Completed Interview Session</Label>
                <Select
                  id="align-session-select"
                  value={selectedSessionId}
                  onChange={(e) => {
                    const sid = e.target.value;
                    setSelectedSessionId(sid);
                    const matched = completedSessionsQuery.data?.sessions.find(
                      (s) => s.session_id === sid
                    );
                    if (matched) setSessionJobRole(matched.job_role);
                  }}
                >
                  <option value="">Select completed interview...</option>
                  {(completedSessionsQuery.data?.sessions ?? []).map((s) => (
                    <option key={s.session_id} value={s.session_id}>
                      {s.job_role} — {s.candidate_name || s.session_id.slice(0, 8)}
                    </option>
                  ))}
                </Select>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="align-session-id-input">Session UUID (Manual Override)</Label>
                <Input
                  id="align-session-id-input"
                  placeholder="Session UUID"
                  value={selectedSessionId}
                  onChange={(e) => setSelectedSessionId(e.target.value)}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="align-job-role">Job Role</Label>
                <Input
                  id="align-job-role"
                  value={sessionJobRole}
                  onChange={(e) => setSessionJobRole(e.target.value)}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="align-resume-file">Resume File (.pdf, .docx, .txt)</Label>
                <Input
                  id="align-resume-file"
                  type="file"
                  accept=".pdf,.docx,.txt"
                  onChange={(e) => {
                    setAlignError(null);
                    setSessionFile(e.target.files?.[0] ?? null);
                  }}
                />
              </div>

              <Button
                className="w-full"
                disabled={sessionMutation.isPending}
                onClick={() => sessionMutation.mutate()}
              >
                {sessionMutation.isPending ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Aligning with Transcript...
                  </>
                ) : (
                  <>
                    <Sparkles className="h-4 w-4" />
                    Run Session Alignment
                  </>
                )}
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-3">
            <CardHeader>
              <CardTitle className="text-base">Resume–Interview Alignment Report</CardTitle>
              <CardDescription>
                Advisory verification of stated resume claims vs. spoken interview responses
              </CardDescription>
            </CardHeader>
            <CardContent>
              {!alignResult ? (
                <div className="flex flex-col items-center justify-center py-12 text-center text-sm text-muted-foreground">
                  <Sparkles className="mb-2 h-8 w-8 opacity-50" />
                  Select a completed session and upload a resume to compare claims against spoken
                  answers.
                </div>
              ) : (
                <div className="space-y-5">
                  <div className="rounded-xl border border-border bg-muted/30 p-4">
                    <p className="text-xs text-muted-foreground">
                      Session {alignResult.session_id.slice(0, 8)} · {alignResult.job_role}
                    </p>
                    <p className="mt-1 text-3xl font-semibold">
                      {alignResult.resume_interview_alignment.alignment_score}
                      <span className="text-sm font-normal text-muted-foreground">/100</span>
                    </p>
                  </div>

                  <p className="text-sm leading-relaxed">
                    {alignResult.resume_interview_alignment.summary}
                  </p>

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">
                        Strengths Confirmed
                      </h4>
                      <ul className="list-disc space-y-1 pl-4 text-sm text-muted-foreground">
                        {alignResult.resume_interview_alignment.strengths_confirmed.map((s, idx) => (
                          <li key={idx}>{s}</li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-400">
                        Gaps or Discrepancies
                      </h4>
                      <ul className="list-disc space-y-1 pl-4 text-sm text-muted-foreground">
                        {alignResult.resume_interview_alignment.gaps_or_discrepancies.map(
                          (g, idx) => (
                            <li key={idx}>{g}</li>
                          )
                        )}
                      </ul>
                    </div>
                  </div>

                  <div>
                    <h4 className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      <HelpCircle className="h-3.5 w-3.5 text-primary" />
                      Suggested Follow-up Questions
                    </h4>
                    <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                      {alignResult.resume_interview_alignment.follow_up_questions.map((q, idx) => (
                        <li key={idx}>{q}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
