import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search, UserCog } from "lucide-react";

import { usersApi } from "@/api/endpoints";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, EmptyState, ErrorBanner, Skeleton } from "@/components/ui/feedback";
import { Input, Label, Select } from "@/components/ui/form-controls";
import { useAuth } from "@/context/AuthContext";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import { formatDateTime } from "@/lib/utils";
import type { UserPublic, UserRole } from "@/types/api";

export function AdminUsersPage() {
  const { user: currentAdmin } = useAuth();
  const { notify } = useToast();
  const queryClient = useQueryClient();

  const [search, setSearch] = React.useState("");
  const [roleFilter, setRoleFilter] = React.useState("");
  const [page, setPage] = React.useState(1);
  const pageSize = 15;

  const [editing, setEditing] = React.useState<UserPublic | null>(null);
  const [nextRole, setNextRole] = React.useState<UserRole>("candidate");
  const [nextActive, setNextActive] = React.useState(true);

  const usersQuery = useQuery({
    queryKey: ["admin-users", { search, roleFilter, page, pageSize }],
    queryFn: () =>
      usersApi.list({
        search: search.trim() || undefined,
        role: roleFilter || undefined,
        page,
        page_size: pageSize,
      }),
  });

  const updateMutation = useMutation({
    mutationFn: () => {
      if (!editing) throw new Error("No user selected.");
      return usersApi.update(editing.id, { role: nextRole, is_active: nextActive });
    },
    onSuccess: (updated) => {
      notify({
        title: "User updated",
        description: `${updated.email} is now ${updated.role} (${updated.is_active ? "active" : "disabled"}).`,
        variant: "success",
      });
      setEditing(null);
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    },
    onError: (err) => {
      notify({
        title: "Update failed",
        description: extractApiError(err).message,
        variant: "error",
      });
    },
  });

  const users = usersQuery.data?.items ?? [];
  const total = usersQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">User &amp; Role Management</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Manage platform accounts, RBAC roles, and account activation. Role/status changes revoke
          active sessions and emit security audit logs.
        </p>
      </div>

      <Card>
        <CardHeader className="border-b border-border pb-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle className="text-base">Directory</CardTitle>
              <CardDescription>{total} accounts found</CardDescription>
            </div>
            <div className="flex flex-wrap gap-2">
              <div className="relative w-56">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  aria-label="Search users"
                  placeholder="Search email or name..."
                  className="pl-8"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
              <Select
                aria-label="Filter role"
                className="w-36"
                value={roleFilter}
                onChange={(e) => {
                  setRoleFilter(e.target.value);
                  setPage(1);
                }}
              >
                <option value="">All roles</option>
                <option value="candidate">Candidate</option>
                <option value="interviewer">Interviewer</option>
                <option value="admin">Admin</option>
              </Select>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {usersQuery.isLoading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : usersQuery.isError ? (
            <div className="p-5">
              <ErrorBanner
                message={extractApiError(usersQuery.error).message}
                onRetry={() => usersQuery.refetch()}
              />
            </div>
          ) : users.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={UserCog}
                title="No users match filters"
                description="Try clearing search or role filters."
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-border bg-muted/40 text-xs font-medium uppercase text-muted-foreground">
                    <tr>
                      <th className="px-5 py-3">User</th>
                      <th className="px-4 py-3">Role</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3">Created</th>
                      <th className="px-5 py-3 text-right">Manage</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {users.map((u) => (
                      <tr key={u.id} className="hover:bg-muted/30">
                        <td className="px-5 py-3">
                          <p className="font-medium">{u.full_name}</p>
                          <p className="text-xs text-muted-foreground">{u.email}</p>
                        </td>
                        <td className="px-4 py-3">
                          <Badge variant="outline" className="capitalize">
                            {u.role}
                          </Badge>
                        </td>
                        <td className="px-4 py-3">
                          <Badge variant={u.is_active ? "success" : "danger"}>
                            {u.is_active ? "Active" : "Disabled"}
                          </Badge>
                        </td>
                        <td className="px-4 py-3 text-xs text-muted-foreground">
                          {formatDateTime(u.created_at)}
                        </td>
                        <td className="px-5 py-3 text-right">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => {
                              setEditing(u);
                              setNextRole(u.role);
                              setNextActive(u.is_active);
                            }}
                          >
                            Edit
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex items-center justify-between border-t border-border px-5 py-3 text-xs text-muted-foreground">
                <span>
                  Page {page} of {totalPages}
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

      <Dialog
        open={Boolean(editing)}
        onClose={() => setEditing(null)}
        title={`Update User — ${editing?.email ?? ""}`}
        description="Modifying role or disabling an account immediately revokes active refresh/access tokens."
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="edit-user-role">Role</Label>
            <Select
              id="edit-user-role"
              value={nextRole}
              disabled={editing?.id === currentAdmin?.id}
              onChange={(e) => setNextRole(e.target.value as UserRole)}
            >
              <option value="candidate">Candidate</option>
              <option value="interviewer">Interviewer</option>
              <option value="admin">Admin</option>
            </Select>
            {editing?.id === currentAdmin?.id ? (
              <p className="text-xs text-muted-foreground">
                Self-demotion is disabled for the currently signed-in administrator.
              </p>
            ) : null}
          </div>

          <label className="flex cursor-pointer items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={nextActive}
              disabled={editing?.id === currentAdmin?.id}
              onChange={(e) => setNextActive(e.target.checked)}
              className="h-4 w-4 rounded border-input"
            />
            <span>Account active</span>
          </label>

          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button disabled={updateMutation.isPending} onClick={() => updateMutation.mutate()}>
              {updateMutation.isPending ? "Saving..." : "Save Changes"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
