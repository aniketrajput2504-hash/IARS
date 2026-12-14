import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  Clock,
  FileAudio,
  FileText,
  FileVideo,
  Filter,
  Play,
  Plus,
  Search,
  Trash2,
  Users,
} from "lucide-react";
import { Link } from "react-router-dom";

import { interviewsApi } from "@/api/endpoints";
import { useAuth } from "@/context/AuthContext";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import { formatBytes, formatDateTime, formatStageLabel } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, EmptyState, ErrorBanner, Skeleton } from "@/components/ui/feedback";
import { Input, Select } from "@/components/ui/form-controls";
import type { InterviewSummary } from "@/types/api";

function statusBadgeVariant(status: string) {
  if (status === "completed") return "success" as const;
  if (status === "failed" || status === "dead_lettered") return "danger" as const;
  if (status === "processing" || status === "queued" || status === "retrying") {
    return "warning" as const;
  }
  return "secondary" as const;
}

export function DashboardPage() {
  const { user } = useAuth();
  const { notify } = useToast();
  const queryClient = useQueryClient();

  const [search, setSearch] = React.useState("");
  const [statusFilter, setStatusFilter] = React.useState("");
  const [jobRoleFilter, setJobRoleFilter] = React.useState("");
  const [page, setPage] = React.useState(1);
  const pageSize = 10;
  const [deleteTarget, setDeleteTarget] = React.useState<InterviewSummary | null>(null);

  const listQuery = useQuery({
    queryKey: ["interviews", { search, statusFilter, jobRoleFilter, page, pageSize }],
    queryFn: () =>
      interviewsApi.list({
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        job_role: jobRoleFilter.trim() || undefined,
        page,
        page_size: pageSize,
      }),
  });

  const analyzeMutation = useMutation({
    mutationFn: (sessionId: string) => interviewsApi.analyze(sessionId),
    onSuccess: (resp) => {
      notify({
        title: "Analysis queued",
        description: `Task ${resp.task_id.slice(0, 8)} is queued for ${resp.session_id.slice(0, 8)}.`,
        variant: "success",
      });
      queryClient.invalidateQueries({ queryKey: ["interviews"] });
    },
    onError: (err) => {
      notify({
        title: "Unable to start analysis",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (sessionId: string) => interviewsApi.deleteInterview(sessionId),
    onSuccess: (resp) => {
      notify({
        title: "Interview deleted",
        description: resp.message,
        variant: "success",
      });
      setDeleteTarget(null);
      queryClient.invalidateQueries({ queryKey: ["interviews"] });
    },
    onError: (err) => {
      notify({
        title: "Delete failed",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  const sessions = listQuery.data?.sessions ?? [];
  const total = listQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const completedCount = sessions.filter((s) => s.status === "completed").length;
  const inProgressCount = sessions.filter(
    (s) => s.status === "queued" || s.status === "processing"
  ).length;

  const isAdmin = user?.role === "admin";
  const isInterviewer = user?.role === "interviewer";
  const isCandidate = user?.role === "candidate";

  const headingTitle = isCandidate
    ? "Candidate Workspace"
    : isInterviewer
      ? "Interviewer Workspace"
      : "Admin Operations Dashboard";

  const headingSubtitle = isCandidate
    ? "Track your interview uploads, analysis progress, released feedback, and ATS resume readiness."
    : isInterviewer
      ? "Review assigned interviews, run AI evaluations, verify transcripts, and release candidate feedback."
      : "Oversee organization interviews, RBAC users, interviewer assignments, and security audit trails.";

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{headingTitle}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{headingSubtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link to="/resumes">
            <Button variant="outline">
              <FileText className="h-4 w-4" />
              Resume Matcher
            </Button>
          </Link>
          <Link to="/upload">
            <Button>
              <Plus className="h-4 w-4" />
              Upload Interview
            </Button>
          </Link>
        </div>
      </div>

      {/* Role-scoped Summary KPIs */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>
              {isInterviewer ? "Assigned Interviews" : isCandidate ? "Your Interviews" : "Total Sessions"}
            </CardDescription>
            <CardTitle className="text-2xl">{total}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Scoped by active RBAC policy
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Completed (Page)</CardDescription>
            <CardTitle className="flex items-center gap-2 text-2xl">
              {completedCount}
              <CheckCircle2 className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Ready for evaluation review
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Active Processing (Page)</CardDescription>
            <CardTitle className="flex items-center gap-2 text-2xl">
              {inProgressCount}
              <Clock className="h-5 w-5 text-amber-600 dark:text-amber-400" />
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Queued / running on Celery workers
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Quick Actions</CardDescription>
            <CardTitle className="text-base">
              {isAdmin ? "Governance" : isInterviewer ? "Resume Alignment" : "ATS Readiness"}
            </CardTitle>
          </CardHeader>
          <CardContent>
            {isAdmin ? (
              <div className="flex flex-wrap gap-2">
                <Link to="/admin/users" className="text-xs font-medium text-primary hover:underline">
                  Manage Users
                </Link>
                <span className="text-muted-foreground">·</span>
                <Link
                  to="/admin/audit-logs"
                  className="text-xs font-medium text-primary hover:underline"
                >
                  Audit Logs
                </Link>
              </div>
            ) : (
              <Link
                to="/resumes"
                className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
              >
                {isInterviewer ? "Align resume with session" : "Match resume with JD"}
                <ArrowRight className="h-3 w-3" />
              </Link>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Filters + Interview Table */}
      <Card>
        <CardHeader className="border-b border-border pb-4">
          <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
            <div>
              <CardTitle>
                {isInterviewer ? "Assigned Interviews" : isCandidate ? "Interview History" : "All Interviews"}
              </CardTitle>
              <CardDescription>
                Filter sessions by keyword, role, or pipeline status.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative w-full sm:w-52">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  aria-label="Search interviews"
                  placeholder="Search role or candidate..."
                  className="pl-8"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
              <Input
                aria-label="Filter by job role"
                placeholder="Job role"
                className="w-full sm:w-36"
                value={jobRoleFilter}
                onChange={(e) => {
                  setJobRoleFilter(e.target.value);
                  setPage(1);
                }}
              />
              <div className="flex items-center gap-1.5">
                <Filter className="h-4 w-4 text-muted-foreground" />
                <Select
                  aria-label="Filter by status"
                  className="w-36"
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All statuses</option>
                  <option value="pending_upload">Pending Upload</option>
                  <option value="uploaded">Uploaded</option>
                  <option value="queued">Queued</option>
                  <option value="processing">Processing</option>
                  <option value="completed">Completed</option>
                  <option value="failed">Failed</option>
                </Select>
              </div>
            </div>
          </div>
        </CardHeader>

        <CardContent className="p-0">
          {listQuery.isLoading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-12 w-full" />
            </div>
          ) : listQuery.isError ? (
            <div className="p-5">
              <ErrorBanner
                message={extractApiError(listQuery.error).message}
                onRetry={() => listQuery.refetch()}
              />
            </div>
          ) : sessions.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={Users}
                title="No interviews found"
                description={
                  search || statusFilter || jobRoleFilter
                    ? "Try adjusting your active filters."
                    : "Upload an interview recording to begin evaluation."
                }
                action={
                  <Link to="/upload">
                    <Button size="sm">
                      <Plus className="h-4 w-4" />
                      Upload Interview
                    </Button>
                  </Link>
                }
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-border bg-muted/40 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th className="px-5 py-3">Role &amp; Candidate</th>
                      <th className="px-4 py-3">Media</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3">Created</th>
                      <th className="px-5 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {sessions.map((item) => (
                      <tr key={item.session_id} className="hover:bg-muted/30">
                        <td className="px-5 py-3.5">
                          <Link
                            to={`/interviews/${item.session_id}`}
                            className="font-medium text-foreground hover:text-primary hover:underline"
                          >
                            {item.job_role}
                          </Link>
                          <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                            <span className="capitalize">{item.experience_level}</span>
                            {item.candidate_name ? (
                              <>
                                <span>·</span>
                                <span>{item.candidate_name}</span>
                              </>
                            ) : null}
                            <span>·</span>
                            <span className="font-mono">{item.session_id.slice(0, 8)}</span>
                          </div>
                        </td>
                        <td className="px-4 py-3.5 text-xs text-muted-foreground">
                          <div className="flex items-center gap-1.5">
                            {item.media_type === "video" ? (
                              <FileVideo className="h-4 w-4 text-primary" />
                            ) : (
                              <FileAudio className="h-4 w-4 text-primary" />
                            )}
                            <div>
                              <p className="max-w-[180px] truncate text-foreground">
                                {item.original_filename}
                              </p>
                              <p>{formatBytes(item.file_size_bytes)}</p>
                            </div>
                          </div>
                        </td>
                        <td className="px-4 py-3.5">
                          <Badge variant={statusBadgeVariant(item.status)}>
                            {formatStageLabel(item.status)}
                          </Badge>
                        </td>
                        <td className="px-4 py-3.5 text-xs text-muted-foreground">
                          {formatDateTime(item.created_at)}
                        </td>
                        <td className="px-5 py-3.5 text-right">
                          <div className="flex items-center justify-end gap-2">
                            {(isAdmin || isInterviewer) && item.status === "uploaded" ? (
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={analyzeMutation.isPending}
                                onClick={() => analyzeMutation.mutate(item.session_id)}
                              >
                                <Play className="h-3.5 w-3.5" />
                                Analyze
                              </Button>
                            ) : null}
                            <Link to={`/interviews/${item.session_id}`}>
                              <Button size="sm" variant="outline">
                                View
                              </Button>
                            </Link>
                            {isAdmin ? (
                              <Button
                                size="icon"
                                variant="ghost"
                                aria-label={`Delete ${item.job_role}`}
                                className="h-8 w-8 text-muted-foreground hover:text-destructive"
                                onClick={() => setDeleteTarget(item)}
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </Button>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Pagination */}
              <div className="flex items-center justify-between border-t border-border px-5 py-3 text-xs text-muted-foreground">
                <span>
                  Page {page} of {totalPages} ({total} total)
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    Previous
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={page >= totalPages}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <Dialog
        open={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        title="Delete interview session"
        description="This soft-deletes the interview record and schedules storage cleanup. Deleted reports cannot be analyzed or downloaded."
      >
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Are you sure you want to delete{" "}
            <strong className="text-foreground">{deleteTarget?.job_role}</strong> (
            <span className="font-mono text-xs">{deleteTarget?.session_id}</span>)?
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={deleteMutation.isPending}
              onClick={() => deleteTarget && deleteMutation.mutate(deleteTarget.session_id)}
            >
              {deleteMutation.isPending ? "Deleting..." : "Delete Interview"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
