import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { ScrollText } from "lucide-react";

import { auditApi } from "@/api/endpoints";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner, Skeleton } from "@/components/ui/feedback";
import { Input, Select } from "@/components/ui/form-controls";
import { extractApiError } from "@/lib/api-client";
import { formatDateTime } from "@/lib/utils";

export function AdminAuditLogsPage() {
  const [actionFilter, setActionFilter] = React.useState("");
  const [resourceFilter, setResourceFilter] = React.useState("");
  const [statusFilter, setStatusFilter] = React.useState("");
  const [page, setPage] = React.useState(1);
  const pageSize = 20;

  const logsQuery = useQuery({
    queryKey: ["audit-logs", { actionFilter, resourceFilter, statusFilter, page, pageSize }],
    queryFn: () =>
      auditApi.list({
        action: actionFilter.trim() || undefined,
        resource_type: resourceFilter.trim() || undefined,
        status: statusFilter || undefined,
        page,
        page_size: pageSize,
      }),
  });

  const items = logsQuery.data?.items ?? [];
  const total = logsQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Security Audit Logs</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Immutable log of authentication events, RBAC denials, transcript views, report releases,
          resume evaluations, and email notifications.
        </p>
      </div>

      <Card>
        <CardHeader className="border-b border-border pb-4">
          <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
            <div>
              <CardTitle className="text-base">Audit Trail</CardTitle>
              <CardDescription>{total} events recorded</CardDescription>
            </div>
            <div className="flex flex-wrap gap-2">
              <Input
                aria-label="Filter by action"
                placeholder="Action (e.g. auth.login)"
                className="w-44"
                value={actionFilter}
                onChange={(e) => {
                  setActionFilter(e.target.value);
                  setPage(1);
                }}
              />
              <Input
                aria-label="Filter by resource type"
                placeholder="Resource type"
                className="w-36"
                value={resourceFilter}
                onChange={(e) => {
                  setResourceFilter(e.target.value);
                  setPage(1);
                }}
              />
              <Select
                aria-label="Filter by status"
                className="w-32"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPage(1);
                }}
              >
                <option value="">All status</option>
                <option value="success">Success</option>
                <option value="denied">Denied</option>
                <option value="failure">Failure</option>
              </Select>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {logsQuery.isLoading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : logsQuery.isError ? (
            <div className="p-5">
              <ErrorBanner
                message={extractApiError(logsQuery.error).message}
                onRetry={() => logsQuery.refetch()}
              />
            </div>
          ) : items.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={ScrollText}
                title="No audit events match filters"
                description="Adjust action, resource, or status filters."
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-muted/40 font-medium uppercase text-muted-foreground">
                    <tr>
                      <th className="px-4 py-3">Timestamp</th>
                      <th className="px-4 py-3">Action</th>
                      <th className="px-4 py-3">Actor Role</th>
                      <th className="px-4 py-3">Resource</th>
                      <th className="px-4 py-3">Outcome</th>
                      <th className="px-4 py-3">Details</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {items.map((item) => (
                      <tr key={item.id} className="hover:bg-muted/30">
                        <td className="whitespace-nowrap px-4 py-3 text-muted-foreground">
                          {formatDateTime(item.created_at)}
                        </td>
                        <td className="px-4 py-3 font-mono font-medium text-foreground">
                          {item.action}
                        </td>
                        <td className="px-4 py-3 capitalize">{item.actor_role || "system"}</td>
                        <td className="px-4 py-3 text-muted-foreground">
                          {item.resource_type}
                          {item.resource_id ? `:${item.resource_id.slice(0, 8)}` : ""}
                        </td>
                        <td className="px-4 py-3">
                          <Badge
                            variant={
                              item.status === "success"
                                ? "success"
                                : item.status === "denied"
                                  ? "warning"
                                  : "danger"
                            }
                          >
                            {item.status}
                          </Badge>
                        </td>
                        <td className="max-w-xs truncate px-4 py-3 font-mono text-[11px] text-muted-foreground">
                          {JSON.stringify(item.details_json)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex items-center justify-between border-t border-border px-5 py-3 text-xs text-muted-foreground">
                <span>
                  Page {page} of {totalPages} ({total} events)
                </span>
                <div className="flex gap-2">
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
    </div>
  );
}
