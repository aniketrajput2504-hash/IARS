import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  FileText,
  Lock,
  Mail,
  Play,
  Quote,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Unlock,
  Volume2,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  PolarAngleAxis,
  PolarGrid,
  PolarRadiusAxis,
  Radar,
  RadarChart,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from "recharts";

import { interviewsApi, notificationsApi } from "@/api/endpoints";
import { TaskProgressPanel } from "@/components/interviews/TaskProgressPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, EmptyState, ErrorBanner, Skeleton } from "@/components/ui/feedback";
import { Input, Label, Textarea } from "@/components/ui/form-controls";
import { useAuth } from "@/context/AuthContext";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import {
  cn,
  formatBytes,
  formatDateTime,
  formatDurationSeconds,
  formatStageLabel,
  formatTimestamp,
} from "@/lib/utils";
import type {
  CandidateInterviewDetailResponse,
  InterviewDetailResponse,
  TranscriptResponse,
} from "@/types/api";

function isCandidateDetail(
  detail: CandidateInterviewDetailResponse | InterviewDetailResponse
): detail is CandidateInterviewDetailResponse {
  return "report_released" in detail;
}

export function InterviewDetailPage() {
  const { sessionId = "" } = useParams();
  const { user } = useAuth();
  const { notify } = useToast();
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = React.useState<"overview" | "transcript" | "evidence">(
    "overview"
  );
  const [activeTaskId, setActiveTaskId] = React.useState<string | null>(null);
  const [mediaUrl, setMediaUrl] = React.useState<{ url: string; type: string; name: string } | null>(
    null
  );

  // Admin break-glass reason modal / prompt state
  const [accessReasonInput, setAccessReasonInput] = React.useState("");
  const [submittedReason, setSubmittedReason] = React.useState("");
  const [transcriptData, setTranscriptData] = React.useState<TranscriptResponse | null>(null);
  const [transcriptError, setTranscriptError] = React.useState<string | null>(null);
  const [loadingTranscript, setLoadingTranscript] = React.useState(false);
  const [transcriptQuery, setTranscriptQuery] = React.useState("");

  // Export modal state (prompts admin reason when needed)
  const [exportDialogOpen, setExportDialogOpen] = React.useState(false);
  const [exportReason, setExportReason] = React.useState("");

  // Release / Revoke modal state
  const [releaseModalMode, setReleaseModalMode] = React.useState<"release" | "revoke" | null>(null);
  const [releaseReason, setReleaseReason] = React.useState("");
  const [includeScores, setIncludeScores] = React.useState(true);

  // Email modal state
  const [emailModalOpen, setEmailModalOpen] = React.useState(false);
  const [toEmail, setToEmail] = React.useState("");
  const [candidateName, setCandidateName] = React.useState("");

  const detailQuery = useQuery({
    queryKey: ["interview-detail", sessionId],
    queryFn: () => interviewsApi.getDetail(sessionId),
    enabled: Boolean(sessionId),
  });

  const detail = detailQuery.data;
  const staffDetail = detail && !isCandidateDetail(detail) ? detail : null;
  const report = staffDetail?.latest_report ?? null;

  React.useEffect(() => {
    if (staffDetail) {
      setToEmail(staffDetail.candidate_email ?? "");
      setCandidateName(staffDetail.candidate_name ?? "");
    }
  }, [staffDetail]);

  const analyzeMutation = useMutation({
    mutationFn: () => interviewsApi.analyze(sessionId),
    onSuccess: (res) => {
      setActiveTaskId(res.task_id);
      notify({
        title: "Analysis queued",
        description: res.message,
        variant: "success",
      });
      detailQuery.refetch();
    },
    onError: (err) => {
      notify({
        title: "Unable to queue analysis",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  const handleLoadMedia = async () => {
    try {
      const res = await interviewsApi.getMediaUrl(sessionId);
      setMediaUrl({ url: res.download_url, type: res.content_type, name: res.filename });
    } catch (err) {
      notify({
        title: "Unable to load media",
        description: extractApiError(err).message,
        variant: "error",
      });
    }
  };

  const fetchTranscript = async (reasonOverride?: string) => {
    setLoadingTranscript(true);
    setTranscriptError(null);
    const effective = (reasonOverride ?? submittedReason).trim() || undefined;
    try {
      const data = await interviewsApi.getTranscript(sessionId, effective);
      setTranscriptData(data);
    } catch (err) {
      const parsed = extractApiError(err);
      setTranscriptError(parsed.message);
    } finally {
      setLoadingTranscript(false);
    }
  };

  const handleOpenTranscriptTab = () => {
    setActiveTab("transcript");
    if (!transcriptData && user?.role !== "candidate") {
      if (user?.role === "interviewer") {
        void fetchTranscript();
      }
    }
  };

  const handleExport = async (format: "json" | "pdf", reasonOverride?: string) => {
    try {
      const reason = reasonOverride?.trim() || undefined;
      if (format === "json") {
        const jsonReport = await interviewsApi.exportJson(sessionId, reason);
        const blob = new Blob([JSON.stringify(jsonReport, null, 2)], {
          type: "application/json",
        });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `interview_report_${sessionId.slice(0, 8)}.json`;
        a.click();
        URL.revokeObjectURL(url);
        notify({ title: "JSON report downloaded", variant: "success" });
      } else {
        const pdfRes = await interviewsApi.exportPdfUrl(sessionId, reason);
        window.open(pdfRes.download_url, "_blank", "noopener,noreferrer");
        notify({
          title: "PDF export link ready",
          description: `Short-lived link valid for ${pdfRes.expires_in}s.`,
          variant: "success",
        });
      }
      setExportDialogOpen(false);
    } catch (err) {
      const parsed = extractApiError(err);
      if (parsed.code === "EXPLICIT_ACCESS_REASON_REQUIRED") {
        setExportDialogOpen(true);
      } else {
        notify({ title: "Export failed", description: parsed.message, variant: "error" });
      }
    }
  };

  const releaseMutation = useMutation({
    mutationFn: async () => {
      if (releaseModalMode === "release") {
        return interviewsApi.releaseReport(sessionId, {
          reason: releaseReason.trim() || null,
          include_scores: includeScores,
        });
      }
      return interviewsApi.revokeRelease(sessionId, {
        reason: releaseReason.trim() || null,
      });
    },
    onSuccess: (res) => {
      notify({
        title:
          res.release_status === "released"
            ? "Candidate feedback released"
            : "Candidate release revoked",
        description: res.note ?? undefined,
        variant: "success",
      });
      setReleaseModalMode(null);
      setReleaseReason("");
      queryClient.invalidateQueries({ queryKey: ["interview-detail", sessionId] });
    },
    onError: (err) => {
      notify({
        title: "Release action failed",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  const emailMutation = useMutation({
    mutationFn: () =>
      notificationsApi.sendEmail({
        session_id: sessionId,
        to_email: toEmail.trim(),
        candidate_name: candidateName.trim() || null,
      }),
    onSuccess: (res) => {
      setEmailModalOpen(false);
      setActiveTaskId(res.task_id);
      notify({
        title: "Email notification queued",
        description: res.message,
        variant: "success",
      });
    },
    onError: (err) => {
      notify({
        title: "Email delivery rejected",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  if (detailQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-64" />
        <Skeleton className="h-44 w-full" />
        <Skeleton className="h-80 w-full" />
      </div>
    );
  }

  if (detailQuery.isError || !detail) {
    return (
      <div className="space-y-4">
        <Link to="/dashboard" className="inline-flex items-center gap-1.5 text-sm text-primary hover:underline">
          <ArrowLeft className="h-4 w-4" />
          Back to Dashboard
        </Link>
        <ErrorBanner
          message={
            detailQuery.error
              ? extractApiError(detailQuery.error).message
              : "Interview not found."
          }
          onRetry={() => detailQuery.refetch()}
        />
      </div>
    );
  }

  // Strictly isolated Candidate View (CandidateInterviewDetailResponse)
  if (isCandidateDetail(detail)) {
    const fb = detail.candidate_feedback;
    const scoreBars = fb?.scores
      ? Object.entries(fb.scores).map(([k, v]) => ({
          dimension: formatStageLabel(k),
          score: v,
        }))
      : [];

    return (
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <Link
              to="/dashboard"
              className="mb-2 inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Interview History
            </Link>
            <h1 className="text-2xl font-semibold tracking-tight">{detail.job_role}</h1>
            <p className="mt-0.5 text-sm text-muted-foreground">
              <span className="capitalize">{detail.experience_level}</span> ·{" "}
              {detail.original_filename} ({formatBytes(detail.file_size_bytes)}) · Uploaded{" "}
              {formatDateTime(detail.created_at)}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant={detail.status === "completed" ? "success" : "secondary"}>
              {formatStageLabel(detail.status)}
            </Badge>
            <Button variant="outline" size="sm" onClick={handleLoadMedia}>
              <Volume2 className="h-4 w-4" />
              Play Recording
            </Button>
          </div>
        </div>

        {mediaUrl ? (
          <Card>
            <CardContent className="p-4">
              <p className="mb-2 text-xs font-medium text-muted-foreground">
                Authorized recording playback ({mediaUrl.name})
              </p>
              {mediaUrl.type.startsWith("video/") ? (
                <video controls src={mediaUrl.url} className="max-h-80 w-full rounded-lg bg-black" />
              ) : (
                <audio controls src={mediaUrl.url} className="w-full" />
              )}
            </CardContent>
          </Card>
        ) : null}

        {!detail.report_released || !fb ? (
          <EmptyState
            icon={Lock}
            title="Feedback Pending Release"
            description="Your interview recording has been recorded, and candidate-facing feedback will appear here once reviewed and released by your interviewer or recruiting team."
          />
        ) : (
          <div className="space-y-6">
            <div className="flex items-start gap-2.5 rounded-xl border border-indigo-200 bg-indigo-50/70 p-4 text-xs text-indigo-950 dark:border-indigo-900 dark:bg-indigo-950/30 dark:text-indigo-200">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <p className="font-semibold">Released Candidate Feedback</p>
                <p className="mt-0.5">{fb.advisory_notice}</p>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              {fb.overall_score !== null && fb.overall_score !== undefined ? (
                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>Advisory Overall Score</CardDescription>
                    <CardTitle className="text-3xl">{fb.overall_score}/100</CardTitle>
                  </CardHeader>
                </Card>
              ) : null}
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>Speaking Pace</CardDescription>
                  <CardTitle className="text-2xl">
                    {fb.communication_metrics.speaking_pace_wpm ??
                      fb.communication_metrics.speech_pace_wpm ??
                      "—"}{" "}
                    <span className="text-xs font-normal text-muted-foreground">WPM</span>
                  </CardTitle>
                </CardHeader>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>Duration / Fillers</CardDescription>
                  <CardTitle className="text-xl">
                    {formatDurationSeconds(fb.communication_metrics.speaking_duration_seconds)}{" "}
                    <span className="text-xs font-normal text-muted-foreground">
                      ({fb.communication_metrics.filler_rate_pct ?? 0}% filler)
                    </span>
                  </CardTitle>
                </CardHeader>
              </Card>
            </div>

            {scoreBars.length > 0 ? (
              <Card>
                <CardHeader>
                  <CardTitle>Released Competency Breakdown</CardTitle>
                </CardHeader>
                <CardContent className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={scoreBars}>
                      <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                      <XAxis dataKey="dimension" tick={{ fontSize: 11 }} />
                      <YAxis domain={[0, 10]} />
                      <RechartsTooltip />
                      <Bar dataKey="score" fill="#4f46e5" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            ) : null}

            <div className="grid gap-4 md:grid-cols-3">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Strengths</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                    {fb.strengths.map((s, idx) => (
                      <li key={idx}>{s}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Areas for Improvement</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                    {fb.areas_for_improvement.map((s, idx) => (
                      <li key={idx}>{s}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Recommendations</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                    {fb.recommendations.map((s, idx) => (
                      <li key={idx}>{s}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            </div>

            {fb.assessment_limitations.length > 0 ? (
              <Card>
                <CardHeader>
                  <CardTitle className="text-sm">Assessment Limitations</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                    {fb.assessment_limitations.map((lim, idx) => (
                      <li key={idx}>{lim}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  // Interviewer & Admin Rich Evaluation View
  const radarData = report?.scores
    ? Object.entries(report.scores).map(([key, value]) => ({
        subject: formatStageLabel(key),
        score: value,
        fullMark: 10,
      }))
    : [];

  const filteredSegments = (transcriptData?.segments ?? []).filter((seg) =>
    transcriptQuery.trim()
      ? seg.text.toLowerCase().includes(transcriptQuery.trim().toLowerCase())
      : true
  );

  const releaseStatus = report?.release_status ?? "pending";
  const isReleased = releaseStatus === "released";

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <Link
            to="/dashboard"
            className="mb-2 inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Dashboard
          </Link>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-semibold tracking-tight">{staffDetail!.job_role}</h1>
            <Badge variant={staffDetail!.status === "completed" ? "success" : "warning"}>
              {formatStageLabel(staffDetail!.status)}
            </Badge>
            {report ? (
              <Badge variant={isReleased ? "success" : releaseStatus === "revoked" ? "danger" : "outline"}>
                Release: {formatStageLabel(releaseStatus)}
              </Badge>
            ) : null}
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            Candidate: {staffDetail!.candidate_name || "Unlisted"}{" "}
            {staffDetail!.candidate_email ? `(${staffDetail!.candidate_email})` : ""} ·{" "}
            <span className="capitalize">{staffDetail!.experience_level}</span> ·{" "}
            {staffDetail!.original_filename} ({formatBytes(staffDetail!.file_size_bytes)})
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {staffDetail!.status === "uploaded" || staffDetail!.status === "failed" ? (
            <Button
              size="sm"
              disabled={analyzeMutation.isPending}
              onClick={() => analyzeMutation.mutate()}
            >
              <Play className="h-3.5 w-3.5" />
              Run AI Analysis
            </Button>
          ) : null}
          <Button size="sm" variant="outline" onClick={handleLoadMedia}>
            <Volume2 className="h-3.5 w-3.5" />
            Media
          </Button>
          {report ? (
            <>
              <Button size="sm" variant="outline" onClick={() => handleExport("json", exportReason)}>
                <Download className="h-3.5 w-3.5" />
                JSON
              </Button>
              <Button size="sm" variant="outline" onClick={() => handleExport("pdf", exportReason)}>
                <FileText className="h-3.5 w-3.5" />
                PDF
              </Button>
              {isReleased ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setReleaseModalMode("revoke")}
                >
                  <Lock className="h-3.5 w-3.5" />
                  Revoke Release
                </Button>
              ) : (
                <Button size="sm" onClick={() => setReleaseModalMode("release")}>
                  <Unlock className="h-3.5 w-3.5" />
                  Release Feedback
                </Button>
              )}
              <Button
                size="sm"
                variant={isReleased ? "secondary" : "outline"}
                onClick={() => setEmailModalOpen(true)}
              >
                <Mail className="h-3.5 w-3.5" />
                Email Candidate
              </Button>
            </>
          ) : null}
          <Link
            to={`/resumes?session_id=${encodeURIComponent(sessionId)}&job_role=${encodeURIComponent(
              staffDetail!.job_role
            )}`}
          >
            <Button size="sm" variant="ghost">
              <Sparkles className="h-3.5 w-3.5" />
              Match Resume
            </Button>
          </Link>
        </div>
      </div>

      {activeTaskId ? (
        <TaskProgressPanel
          taskId={activeTaskId}
          onCompleted={() => {
            detailQuery.refetch();
            notify({ title: "Evaluation completed", variant: "success" });
          }}
        />
      ) : null}

      {mediaUrl ? (
        <Card>
          <CardContent className="p-4">
            <p className="mb-2 text-xs font-medium text-muted-foreground">
              Private S3 Playback ({mediaUrl.name})
            </p>
            {mediaUrl.type.startsWith("video/") ? (
              <video controls src={mediaUrl.url} className="max-h-80 w-full rounded-lg bg-black" />
            ) : (
              <audio controls src={mediaUrl.url} className="w-full" />
            )}
          </CardContent>
        </Card>
      ) : null}

      {/* Navigation Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-border">
        {(
          [
            { id: "overview", label: "Evaluation & Metrics" },
            { id: "transcript", label: "Transcript Viewer" },
            { id: "evidence", label: "Evidence & Model Provenance" },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() =>
              tab.id === "transcript" ? handleOpenTranscriptTab() : setActiveTab(tab.id)
            }
            className={cn(
              "border-b-2 px-4 py-2 text-sm font-medium transition-colors",
              activeTab === tab.id
                ? "border-primary text-primary"
                : "border-transparent text-muted-foreground hover:text-foreground"
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === "overview" ? (
        !report ? (
          <EmptyState
            icon={Sparkles}
            title="No evaluation report yet"
            description="Run AI analysis to transcribe the interview, calculate deterministic speaking metrics, and generate rubric-grounded feedback."
            action={
              staffDetail!.status === "uploaded" || staffDetail!.status === "failed" ? (
                <Button size="sm" onClick={() => analyzeMutation.mutate()}>
                  <Play className="h-4 w-4" />
                  Run AI Analysis
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="space-y-6">
            <div className="flex items-start gap-2.5 rounded-xl border border-indigo-200 bg-indigo-50/70 p-4 text-xs text-indigo-950 dark:border-indigo-900 dark:bg-indigo-950/30 dark:text-indigo-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <p className="font-semibold">Human Review Required (Advisory Output)</p>
                <p className="mt-0.5">
                  {report.advisory_notice ||
                    "AI-generated assessment is advisory feedback requiring human review."}
                </p>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>Overall Score</CardDescription>
                  <CardTitle className="text-3xl">
                    {report.overall_score ?? staffDetail?.latest_overall_score ?? 0}
                    <span className="text-sm font-normal text-muted-foreground">/100</span>
                  </CardTitle>
                </CardHeader>
                <CardContent className="text-xs text-muted-foreground">
                  Recommended:{" "}
                  <strong className="text-foreground">
                    {report.recommended_for_role ? "Yes" : "Needs review"}
                  </strong>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>Speaking Pace</CardDescription>
                  <CardTitle className="text-2xl">
                    {report.audio?.speaking_pace_wpm ?? report.audio?.pace_wpm ?? "—"}{" "}
                    <span className="text-xs font-normal text-muted-foreground">WPM</span>
                  </CardTitle>
                </CardHeader>
                <CardContent className="text-xs text-muted-foreground">
                  Total duration: {formatDurationSeconds(report.audio?.duration_sec)}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>Filler Word Rate</CardDescription>
                  <CardTitle className="text-2xl">
                    {report.audio?.filler_words?.filler_rate_pct ?? 0}%
                  </CardTitle>
                </CardHeader>
                <CardContent className="text-xs text-muted-foreground">
                  {report.audio?.filler_words?.total_filler_words ?? 0} detected fillers
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>Pause Signal</CardDescription>
                  <CardTitle className="text-2xl">
                    {report.audio?.pause_analysis?.available
                      ? report.audio.pause_analysis.pause_count ?? 0
                      : "N/A"}
                  </CardTitle>
                </CardHeader>
                <CardContent className="text-xs text-muted-foreground">
                  {report.audio?.pause_analysis?.available
                    ? `Avg ${report.audio.pause_analysis.avg_pause_duration_seconds ?? 0}s`
                    : "Emotion signal disabled (excluded from score)"}
                </CardContent>
              </Card>
            </div>

            {radarData.length > 0 ? (
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">8-Dimension Competency Radar</CardTitle>
                    <CardDescription>Rubric scale 1–10 per dimension</CardDescription>
                  </CardHeader>
                  <CardContent className="h-72">
                    <ResponsiveContainer width="100%" height="100%">
                      <RadarChart data={radarData}>
                        <PolarGrid strokeOpacity={0.3} />
                        <PolarAngleAxis dataKey="subject" tick={{ fontSize: 10 }} />
                        <PolarRadiusAxis domain={[0, 10]} tick={{ fontSize: 10 }} />
                        <Radar
                          name="Score"
                          dataKey="score"
                          stroke="#4f46e5"
                          fill="#4f46e5"
                          fillOpacity={0.28}
                        />
                        <RechartsTooltip />
                      </RadarChart>
                    </ResponsiveContainer>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">Dimension Score Comparison</CardTitle>
                    <CardDescription>Structured Gemini evaluation breakdown</CardDescription>
                  </CardHeader>
                  <CardContent className="h-72">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={radarData} layout="vertical" margin={{ left: 28 }}>
                        <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                        <XAxis type="number" domain={[0, 10]} />
                        <YAxis dataKey="subject" type="category" width={128} tick={{ fontSize: 11 }} />
                        <RechartsTooltip />
                        <Bar dataKey="score" fill="#4f46e5" radius={[0, 6, 6, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </CardContent>
                </Card>
              </div>
            ) : null}

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Technical &amp; Communication Narrative</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 md:grid-cols-3">
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Technical Assessment
                  </h4>
                  <p className="mt-1.5 text-sm leading-relaxed">
                    {report.technical_feedback?.technical_assessment ||
                      report.summary?.assessment ||
                      "No narrative available."}
                  </p>
                </div>
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Communication Feedback
                  </h4>
                  <p className="mt-1.5 text-sm leading-relaxed">
                    {report.technical_feedback?.communication_feedback || "Unavailable."}
                  </p>
                </div>
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Answer Relevance
                  </h4>
                  <p className="mt-1.5 text-sm leading-relaxed">
                    {report.technical_feedback?.answer_relevance || "Unavailable."}
                  </p>
                </div>
              </CardContent>
            </Card>

            <div className="grid gap-4 md:grid-cols-3">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Strengths</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                    {(report.strengths ?? []).map((s, idx) => (
                      <li key={idx}>{s}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Weaknesses</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                    {(report.weaknesses ?? []).map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Improvement Tips</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
                    {(report.improvement_tips ?? []).map((t, idx) => (
                      <li key={idx}>{t}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            </div>
          </div>
        )
      ) : null}

      {activeTab === "transcript" ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Timestamped Interview Transcript</CardTitle>
            <CardDescription>
              Access is audit-logged (`interview.transcript.viewed`). Unassigned admins must provide
              an explicit access reason (&gt;= 5 chars).
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {user?.role === "admin" && !transcriptData ? (
              <div className="flex flex-col gap-3 rounded-lg border border-border bg-muted/40 p-4 sm:flex-row sm:items-end">
                <div className="flex-1 space-y-1.5">
                  <Label htmlFor="admin-transcript-reason">
                    Administrator Access Reason (min 5 characters)
                  </Label>
                  <Input
                    id="admin-transcript-reason"
                    placeholder="e.g., QA audit review of scoring accuracy"
                    value={accessReasonInput}
                    onChange={(e) => setAccessReasonInput(e.target.value)}
                  />
                </div>
                <Button
                  disabled={loadingTranscript || accessReasonInput.trim().length < 5}
                  onClick={() => {
                    setSubmittedReason(accessReasonInput);
                    void fetchTranscript(accessReasonInput);
                  }}
                >
                  {loadingTranscript ? "Loading..." : "Load Audited Transcript"}
                </Button>
              </div>
            ) : null}

            {transcriptError ? (
              <ErrorBanner message={transcriptError} onRetry={() => void fetchTranscript()} />
            ) : null}

            {loadingTranscript ? <Skeleton className="h-48 w-full" /> : null}

            {transcriptData ? (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                    <Badge variant="outline">{transcriptData.language.toUpperCase()}</Badge>
                    <span>
                      {transcriptData.word_count} words ·{" "}
                      {formatDurationSeconds(transcriptData.duration_seconds)}
                    </span>
                    <span>Model: {transcriptData.model_name}</span>
                  </div>
                  <div className="relative w-full sm:w-64">
                    <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                    <Input
                      placeholder="Search transcript segments..."
                      className="pl-8"
                      value={transcriptQuery}
                      onChange={(e) => setTranscriptQuery(e.target.value)}
                    />
                  </div>
                </div>

                {transcriptData.is_silent ? (
                  <p className="rounded-lg border border-border p-4 text-sm text-muted-foreground">
                    Recording was silent or contained zero recognizable spoken words.
                  </p>
                ) : filteredSegments.length > 0 ? (
                  <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
                    {filteredSegments.map((seg, idx) => (
                      <div
                        key={idx}
                        className="flex gap-3 rounded-lg border border-border bg-background p-3 text-sm"
                      >
                        <span className="shrink-0 font-mono text-xs text-primary">
                          [{formatTimestamp(seg.start)}–{formatTimestamp(seg.end)}]
                        </span>
                        <p className="leading-relaxed">{seg.text}</p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="rounded-lg border border-border p-4 text-sm leading-relaxed">
                    {transcriptData.full_text}
                  </p>
                )}
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {activeTab === "evidence" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Supporting Verbatim Evidence</CardTitle>
              <CardDescription>
                Grounded quotes linking AI rubric claims to transcript statements
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {(report?.supporting_evidence ?? []).length === 0 ? (
                <p className="text-sm text-muted-foreground">No evidence citations recorded.</p>
              ) : (
                (report?.supporting_evidence ?? []).map((ev, idx) => (
                  <div key={idx} className="rounded-lg border border-border bg-muted/30 p-3 text-sm">
                    <p className="font-medium text-foreground">{ev.claim}</p>
                    <p className="mt-1.5 flex items-start gap-1.5 text-xs italic text-muted-foreground">
                      <Quote className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
                      <span>&ldquo;{ev.transcript_quote}&rdquo;</span>
                    </p>
                  </div>
                ))
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">Model Provenance &amp; Limitations</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4 text-sm">
              <div className="grid grid-cols-2 gap-2 rounded-lg border border-border p-3 text-xs">
                <div>
                  <span className="text-muted-foreground">Gemini Model</span>
                  <p className="font-mono font-medium">
                    {report?.model_metadata?.gemini_model || "—"}
                  </p>
                </div>
                <div>
                  <span className="text-muted-foreground">Whisper Model</span>
                  <p className="font-mono font-medium">
                    {report?.model_metadata?.whisper_model || "—"}
                  </p>
                </div>
                <div>
                  <span className="text-muted-foreground">Prompt / Rubric</span>
                  <p className="font-mono font-medium">
                    {report?.model_metadata?.prompt_version || "—"} /{" "}
                    {report?.model_metadata?.rubric_version || "—"}
                  </p>
                </div>
                <div>
                  <span className="text-muted-foreground">Emotion Scoring</span>
                  <p className="font-medium">
                    {report?.emotion_profile?.enabled ? "Advisory Only" : "Disabled (Excluded)"}
                  </p>
                </div>
              </div>
              <div>
                <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Assessment Limitations
                </h4>
                <ul className="list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                  {(report?.assessment_limitations ?? []).map((lim, idx) => (
                    <li key={idx}>{lim}</li>
                  ))}
                </ul>
              </div>
            </CardContent>
          </Card>
        </div>
      ) : null}

      {/* Admin Export Reason Dialog */}
      <Dialog
        open={exportDialogOpen}
        onClose={() => setExportDialogOpen(false)}
        title="Explicit Export Audit Reason Required"
        description="Unassigned administrators must supply an audit reason (>= 5 characters) before exporting reports."
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="export-reason">Audit Reason</Label>
            <Input
              id="export-reason"
              placeholder="e.g., Calibration review requested by hiring lead"
              value={exportReason}
              onChange={(e) => setExportReason(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setExportDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="outline"
              disabled={exportReason.trim().length < 5}
              onClick={() => handleExport("json", exportReason)}
            >
              Export JSON
            </Button>
            <Button
              disabled={exportReason.trim().length < 5}
              onClick={() => handleExport("pdf", exportReason)}
            >
              Export PDF
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Release / Revoke Dialog */}
      <Dialog
        open={Boolean(releaseModalMode)}
        onClose={() => setReleaseModalMode(null)}
        title={
          releaseModalMode === "release"
            ? "Release Candidate Feedback"
            : "Revoke Candidate Feedback Access"
        }
        description={
          releaseModalMode === "release"
            ? "Publishes allowlisted feedback (never internal notes or raw transcript quotes) to the candidate."
            : "Immediately blocks future candidate reads and cancels unsent emails. Note: previously downloaded copies cannot be recalled."
        }
      >
        <div className="space-y-4">
          {releaseModalMode === "release" ? (
            <label className="flex cursor-pointer items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={includeScores}
                onChange={(e) => setIncludeScores(e.target.checked)}
                className="h-4 w-4 rounded border-input"
              />
              <span>Include overall and rubric dimension scores in released view</span>
            </label>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="release-reason">Audit Reason (Optional)</Label>
            <Textarea
              id="release-reason"
              placeholder="Document review decision..."
              value={releaseReason}
              onChange={(e) => setReleaseReason(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setReleaseModalMode(null)}>
              Cancel
            </Button>
            <Button
              variant={releaseModalMode === "revoke" ? "destructive" : "default"}
              disabled={releaseMutation.isPending}
              onClick={() => releaseMutation.mutate()}
            >
              <CheckCircle2 className="h-4 w-4" />
              {releaseMutation.isPending
                ? "Submitting..."
                : releaseModalMode === "release"
                  ? "Confirm Release"
                  : "Confirm Revoke"}
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Email Notification Dialog */}
      <Dialog
        open={emailModalOpen}
        onClose={() => setEmailModalOpen(false)}
        title="Send Candidate Feedback Email"
        description="Enqueues an asynchronous Celery notification rendered strictly from released candidate-facing feedback."
      >
        <div className="space-y-4">
          {!isReleased ? (
            <ErrorBanner
              title="Report release required first"
              message="Candidate feedback must be explicitly released before queueing an email notification."
            />
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="email-recipient">Authorized Candidate Email</Label>
            <Input
              id="email-recipient"
              type="email"
              value={toEmail}
              onChange={(e) => setToEmail(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="email-cand-name">Candidate Name</Label>
            <Input
              id="email-cand-name"
              value={candidateName}
              onChange={(e) => setCandidateName(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setEmailModalOpen(false)}>
              Cancel
            </Button>
            <Button
              disabled={!isReleased || !toEmail.trim() || emailMutation.isPending}
              onClick={() => emailMutation.mutate()}
            >
              <Send className="h-4 w-4" />
              {emailMutation.isPending ? "Queueing..." : "Queue Email"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
