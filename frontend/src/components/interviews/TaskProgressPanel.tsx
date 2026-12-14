import * as React from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Loader2, RefreshCw } from "lucide-react";

import { tasksApi } from "@/api/endpoints";
import { useAuth } from "@/context/AuthContext";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import { cn, formatDateTime, formatStageLabel } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorBanner } from "@/components/ui/feedback";

const ACTIVE_STATUSES = new Set(["queued", "processing", "retrying"]);
const RETRYABLE_STATUSES = new Set(["failed", "dead_lettered"]);

export function TaskProgressPanel({
  taskId,
  onCompleted,
}: {
  taskId: string;
  onCompleted?: () => void;
}) {
  const { user } = useAuth();
  const { notify } = useToast();
  const completedNotifiedRef = React.useRef(false);

  const statusQuery = useQuery({
    queryKey: ["task-status", taskId],
    queryFn: () => tasksApi.getStatus(taskId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return !st || ACTIVE_STATUSES.has(st) ? 2000 : false;
    },
  });

  const retryMutation = useMutation({
    mutationFn: () => tasksApi.retry(taskId),
    onSuccess: (res) => {
      completedNotifiedRef.current = false;
      notify({
        title: "Task re-queued",
        description: res.message,
        variant: "success",
      });
      statusQuery.refetch();
    },
    onError: (err) => {
      notify({
        title: "Retry failed",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  React.useEffect(() => {
    if (statusQuery.data?.status === "completed" && !completedNotifiedRef.current) {
      completedNotifiedRef.current = true;
      onCompleted?.();
    }
  }, [statusQuery.data?.status, onCompleted]);

  if (statusQuery.isError) {
    return (
      <ErrorBanner
        title="Task polling error"
        message={extractApiError(statusQuery.error).message}
        onRetry={() => statusQuery.refetch()}
      />
    );
  }

  const task = statusQuery.data;
  const pct = Math.min(100, Math.max(0, task?.progress_pct ?? 0));
  const isRunning = !task || ACTIVE_STATUSES.has(task.status);
  const canRetry =
    task &&
    RETRYABLE_STATUSES.has(task.status) &&
    (user?.role === "admin" || user?.role === "interviewer");

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2 text-base">
              {task?.status === "completed" ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              ) : isRunning ? (
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
              ) : (
                <AlertTriangle className="h-4 w-4 text-rose-600 dark:text-rose-400" />
              )}
              Background Task Progress
            </CardTitle>
            <CardDescription className="mt-0.5 font-mono text-xs">{taskId}</CardDescription>
          </div>
          {task ? (
            <Badge
              variant={
                task.status === "completed"
                  ? "success"
                  : isRunning
                    ? "warning"
                    : "danger"
              }
            >
              {formatStageLabel(task.status)}
            </Badge>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium text-foreground">
              Stage: {formatStageLabel(task?.current_stage ?? "queued")}
            </span>
            <span className="tabular-nums text-muted-foreground">{pct}%</span>
          </div>
          <div
            role="progressbar"
            aria-valuenow={pct}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-2 w-full overflow-hidden rounded-full bg-muted"
          >
            <div
              className={cn(
                "h-full transition-all duration-300",
                task?.status === "completed"
                  ? "bg-emerald-600"
                  : task && RETRYABLE_STATUSES.has(task.status)
                    ? "bg-rose-600"
                    : "bg-primary"
              )}
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>
            Attempts: {task?.attempt_count ?? 0} / {task?.max_attempts ?? 3}
          </span>
          <span>Updated: {formatDateTime(task?.updated_at)}</span>
        </div>

        {task?.error_message ? (
          <div className="rounded-lg border border-rose-200 bg-rose-50/70 p-3 text-xs text-rose-800 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-200">
            {task.error_message}
          </div>
        ) : null}

        {canRetry ? (
          <div className="flex justify-end">
            <Button
              size="sm"
              variant="outline"
              disabled={retryMutation.isPending}
              onClick={() => retryMutation.mutate()}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {retryMutation.isPending ? "Re-queueing..." : "Retry Failed Task"}
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
