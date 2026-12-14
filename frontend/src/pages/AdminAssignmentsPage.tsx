import * as React from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ShieldCheck, Trash2, UserPlus } from "lucide-react";

import { interviewsApi, usersApi } from "@/api/endpoints";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorBanner, Skeleton } from "@/components/ui/feedback";
import { Label, Select } from "@/components/ui/form-controls";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import type { AssignmentResponse } from "@/types/api";

export function AdminAssignmentsPage() {
  const { notify } = useToast();
  const [sessionId, setSessionId] = React.useState("");
  const [userId, setUserId] = React.useState("");
  const [assignmentRole, setAssignmentRole] = React.useState("panelist");
  const [recentActions, setRecentActions] = React.useState<
    Array<{ type: "assigned" | "revoked"; sessionId: string; userId: string; role?: string; item?: AssignmentResponse }>
  >([]);

  const interviewsQuery = useQuery({
    queryKey: ["admin-assign-interviews"],
    queryFn: () => interviewsApi.list({ page: 1, page_size: 50 }),
  });

  const interviewersQuery = useQuery({
    queryKey: ["admin-assign-interviewers"],
    queryFn: () => usersApi.list({ role: "interviewer", is_active: true, page: 1, page_size: 100 }),
  });

  const assignMutation = useMutation({
    mutationFn: () =>
      interviewsApi.assignInterviewer(sessionId, {
        user_id: userId,
        assignment_role: assignmentRole,
      }),
    onSuccess: (created) => {
      setRecentActions((prev) => [
        { type: "assigned", sessionId, userId, role: created.assignment_role, item: created },
        ...prev,
      ]);
      notify({
        title: "Interviewer assigned",
        description: `Granted ${created.assignment_role} access to session ${sessionId.slice(0, 8)}.`,
        variant: "success",
      });
    },
    onError: (err) => {
      notify({
        title: "Assignment failed",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  const revokeMutation = useMutation({
    mutationFn: () => interviewsApi.revokeAssignment(sessionId, userId),
    onSuccess: () => {
      setRecentActions((prev) => [{ type: "revoked", sessionId, userId }, ...prev]);
      notify({
        title: "Assignment revoked",
        description: `Removed interviewer access from session ${sessionId.slice(0, 8)}.`,
        variant: "success",
      });
    },
    onError: (err) => {
      notify({
        title: "Revocation failed",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Interview Assignments</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Grant or revoke explicit interviewer access to interview sessions (`POST` / `DELETE
          /api/v1/interviews/&#123;session_id&#125;/assignments`).
        </p>
      </div>

      {interviewsQuery.isError ? (
        <ErrorBanner message={extractApiError(interviewsQuery.error).message} />
      ) : null}
      {interviewersQuery.isError ? (
        <ErrorBanner message={extractApiError(interviewersQuery.error).message} />
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <ShieldCheck className="h-4 w-4 text-primary" />
              Manage Session Assignment
            </CardTitle>
            <CardDescription>
              Interviewers only gain access to assigned sessions. Actions are recorded in audit
              logs.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {interviewsQuery.isLoading || interviewersQuery.isLoading ? (
              <div className="space-y-3">
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
              </div>
            ) : (
              <>
                <div className="space-y-1.5">
                  <Label htmlFor="assign-session">Interview Session</Label>
                  <Select
                    id="assign-session"
                    value={sessionId}
                    onChange={(e) => setSessionId(e.target.value)}
                  >
                    <option value="">Select interview session...</option>
                    {(interviewsQuery.data?.sessions ?? []).map((s) => (
                      <option key={s.session_id} value={s.session_id}>
                        {s.job_role} — {s.candidate_name || s.session_id.slice(0, 8)} ({s.status})
                      </option>
                    ))}
                  </Select>
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="assign-user">Active Interviewer</Label>
                  <Select
                    id="assign-user"
                    value={userId}
                    onChange={(e) => setUserId(e.target.value)}
                  >
                    <option value="">Select interviewer account...</option>
                    {(interviewersQuery.data?.items ?? []).map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.full_name} ({u.email})
                      </option>
                    ))}
                  </Select>
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="assign-role">Assignment Role</Label>
                  <Select
                    id="assign-role"
                    value={assignmentRole}
                    onChange={(e) => setAssignmentRole(e.target.value)}
                  >
                    <option value="panelist">Panelist</option>
                    <option value="lead_interviewer">Lead Interviewer</option>
                    <option value="reviewer">Reviewer</option>
                  </Select>
                </div>

                <div className="flex flex-wrap gap-2 pt-2">
                  <Button
                    disabled={!sessionId || !userId || assignMutation.isPending}
                    onClick={() => assignMutation.mutate()}
                  >
                    <UserPlus className="h-4 w-4" />
                    Assign Interviewer
                  </Button>
                  <Button
                    variant="outline"
                    disabled={!sessionId || !userId || revokeMutation.isPending}
                    onClick={() => revokeMutation.mutate()}
                  >
                    <Trash2 className="h-4 w-4" />
                    Revoke Assignment
                  </Button>
                </div>
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Recent Assignment Actions</CardTitle>
            <CardDescription>
              Updates submitted in this browser session (check Audit Logs for historical grants).
            </CardDescription>
          </CardHeader>
          <CardContent>
            {recentActions.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No assignment changes submitted yet in this view.
              </p>
            ) : (
              <div className="space-y-2.5">
                {recentActions.map((act, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between rounded-lg border border-border p-3 text-xs"
                  >
                    <div>
                      <p className="font-mono">
                        Session {act.sessionId.slice(0, 8)} · User {act.userId.slice(0, 8)}
                      </p>
                      {act.role ? (
                        <p className="mt-0.5 text-muted-foreground">Role: {act.role}</p>
                      ) : null}
                    </div>
                    <Badge variant={act.type === "assigned" ? "success" : "warning"}>
                      {act.type}
                    </Badge>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
