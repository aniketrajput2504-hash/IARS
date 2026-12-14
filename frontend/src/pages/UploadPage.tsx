import * as React from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  ArrowRight,
  CheckCircle2,
  CloudUpload,
  FileAudio,
  Loader2,
  Play,
  ShieldCheck,
} from "lucide-react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { z } from "zod";

import { interviewsApi } from "@/api/endpoints";
import { TaskProgressPanel } from "@/components/interviews/TaskProgressPanel";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorBanner } from "@/components/ui/feedback";
import { Input, Label, Select } from "@/components/ui/form-controls";
import { useAuth } from "@/context/AuthContext";
import { useToast } from "@/context/ToastContext";
import { extractApiError } from "@/lib/api-client";
import { cn, formatBytes } from "@/lib/utils";

const ALLOWED_MEDIA_EXTS = [
  ".mp3",
  ".wav",
  ".m4a",
  ".ogg",
  ".flac",
  ".mp4",
  ".webm",
  ".mov",
  ".avi",
];
const MAX_MEDIA_BYTES = 500 * 1024 * 1024;

const uploadSchema = z.object({
  job_role: z.string().trim().min(1, "Job role is required.").max(150),
  experience_level: z.enum(["junior", "mid", "senior", "lead"]),
  candidate_name: z.string().trim().max(150).optional(),
  candidate_email: z
    .string()
    .trim()
    .email("Enter a valid candidate email.")
    .or(z.literal(""))
    .optional(),
  candidate_consent: z.boolean().default(false),
  upload_mode: z.enum(["presigned", "multipart"]),
});

type UploadFormValues = z.infer<typeof uploadSchema>;

export function UploadPage() {
  const { user } = useAuth();
  const { notify } = useToast();
  const isStaff = user?.role === "interviewer" || user?.role === "admin";

  const [selectedFile, setSelectedFile] = React.useState<File | null>(null);
  const [fileError, setFileError] = React.useState<string | null>(null);
  const [submitError, setSubmitError] = React.useState<string | null>(null);
  const [uploadPct, setUploadPct] = React.useState<number>(0);
  const [stageLabel, setStageLabel] = React.useState<string>("");
  const [uploadedSessionId, setUploadedSessionId] = React.useState<string | null>(null);
  const [analysisTaskId, setAnalysisTaskId] = React.useState<string | null>(null);
  const [startingAnalysis, setStartingAnalysis] = React.useState(false);

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<UploadFormValues>({
    resolver: zodResolver(uploadSchema),
    defaultValues: {
      job_role: "Software Engineer",
      experience_level: "mid",
      candidate_name: user?.role === "candidate" ? user.full_name : "",
      candidate_email: user?.role === "candidate" ? user.email : "",
      candidate_consent: user?.role === "candidate",
      upload_mode: "presigned",
    },
  });

  const handleFileChange = (file: File | null) => {
    setFileError(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const lower = file.name.toLowerCase();
    const validExt = ALLOWED_MEDIA_EXTS.some((ext) => lower.endsWith(ext));
    if (!validExt) {
      setSelectedFile(null);
      setFileError(
        `Unsupported file format. Allowed: ${ALLOWED_MEDIA_EXTS.join(", ")}`
      );
      return;
    }
    if (file.size <= 0) {
      setSelectedFile(null);
      setFileError("Selected media file is empty.");
      return;
    }
    if (file.size > MAX_MEDIA_BYTES) {
      setSelectedFile(null);
      setFileError("Media file exceeds the 500 MB upload limit.");
      return;
    }
    setSelectedFile(file);
  };

  const onSubmit = async (values: UploadFormValues) => {
    setSubmitError(null);
    if (!selectedFile) {
      setFileError("Please select an audio or video recording.");
      return;
    }
    if (user?.role === "interviewer") {
      if (!values.candidate_name?.trim()) {
        setError("candidate_name", { message: "Candidate name is required for interviewer uploads." });
        return;
      }
      if (!values.candidate_email?.trim()) {
        setError("candidate_email", { message: "Candidate email is required for interviewer uploads." });
        return;
      }
      if (!values.candidate_consent) {
        setError("candidate_consent", {
          message: "Explicit candidate consent confirmation is required.",
        });
        return;
      }
    }

    try {
      setUploadPct(0);
      if (values.upload_mode === "presigned") {
        setStageLabel("Requesting presigned S3 upload URL...");
        const presign = await interviewsApi.presign({
          filename: selectedFile.name,
          content_type: selectedFile.type || "application/octet-stream",
          file_size_bytes: selectedFile.size,
          job_role: values.job_role,
          experience_level: values.experience_level,
          candidate_name: values.candidate_name?.trim() || null,
          candidate_email: values.candidate_email?.trim() || null,
          candidate_consent: values.candidate_consent,
        });

        setStageLabel("Uploading media directly to object storage...");
        await interviewsApi.putDirectToPresignedUrl({
          uploadUrl: presign.upload_url,
          uploadHeaders: presign.upload_headers,
          file: selectedFile,
          onProgress: setUploadPct,
        });

        setStageLabel("Verifying uploaded media signature...");
        const confirmed = await interviewsApi.confirmPresignedUpload(presign.session_id);
        setUploadedSessionId(confirmed.session_id);
        setUploadPct(100);
        setStageLabel("Upload verified");
        notify({
          title: "Interview uploaded",
          description: `Session ${confirmed.session_id.slice(0, 8)} is verified and ready.`,
          variant: "success",
        });
      } else {
        setStageLabel("Streaming multipart upload to backend...");
        const form = new FormData();
        form.append("file", selectedFile);
        form.append("job_role", values.job_role);
        form.append("experience_level", values.experience_level);
        if (values.candidate_name?.trim()) {
          form.append("candidate_name", values.candidate_name.trim());
        }
        if (values.candidate_email?.trim()) {
          form.append("candidate_email", values.candidate_email.trim());
        }
        form.append("candidate_consent", String(values.candidate_consent));

        const uploaded = await interviewsApi.uploadMultipart(form, setUploadPct);
        setUploadedSessionId(uploaded.session_id);
        setUploadPct(100);
        setStageLabel("Upload verified");
        notify({
          title: "Interview uploaded",
          description: `Session ${uploaded.session_id.slice(0, 8)} uploaded cleanly.`,
          variant: "success",
        });
      }
    } catch (err) {
      setSubmitError(extractApiError(err).message);
      setStageLabel("");
    }
  };

  const handleStartAnalysis = async () => {
    if (!uploadedSessionId) return;
    setStartingAnalysis(true);
    setSubmitError(null);
    try {
      const queued = await interviewsApi.analyze(uploadedSessionId);
      setAnalysisTaskId(queued.task_id);
      notify({
        title: "Analysis queued",
        description: queued.message,
        variant: "success",
      });
    } catch (err) {
      setSubmitError(extractApiError(err).message);
    } finally {
      setStartingAnalysis(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Upload Interview Recording</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Ingest audio or video interviews securely to private object storage using presigned S3
          PUT URLs or server-streamed multipart uploads.
        </p>
      </div>

      {submitError ? <ErrorBanner message={submitError} /> : null}

      {uploadedSessionId ? (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-lg">
              <CheckCircle2 className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
              Interview Ready
            </CardTitle>
            <CardDescription>
              Session ID: <span className="font-mono">{uploadedSessionId}</span>
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap gap-3">
              {isStaff && !analysisTaskId ? (
                <Button onClick={handleStartAnalysis} disabled={startingAnalysis}>
                  {startingAnalysis ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Queueing Analysis...
                    </>
                  ) : (
                    <>
                      <Play className="h-4 w-4" />
                      Start AI Analysis
                    </>
                  )}
                </Button>
              ) : null}
              <Link to={`/interviews/${uploadedSessionId}`}>
                <Button variant="outline">
                  Open Interview Session
                  <ArrowRight className="h-4 w-4" />
                </Button>
              </Link>
              <Button
                variant="ghost"
                onClick={() => {
                  setUploadedSessionId(null);
                  setAnalysisTaskId(null);
                  setSelectedFile(null);
                  setUploadPct(0);
                }}
              >
                Upload Another
              </Button>
            </div>
            {analysisTaskId ? <TaskProgressPanel taskId={analysisTaskId} /> : null}
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>Recording Metadata &amp; File</CardTitle>
            <CardDescription>
              Accepted formats: {ALLOWED_MEDIA_EXTS.join(", ")} (max 500 MB)
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit(onSubmit)} className="space-y-5" noValidate>
              {/* File picker */}
              <div className="space-y-2">
                <Label htmlFor="interview-file">Media File</Label>
                <label
                  htmlFor="interview-file"
                  className={cn(
                    "flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed p-6 text-center transition-colors",
                    selectedFile
                      ? "border-primary/60 bg-primary/5"
                      : "border-border hover:border-primary/40 hover:bg-muted/40"
                  )}
                >
                  {selectedFile ? (
                    <>
                      <FileAudio className="mb-2 h-8 w-8 text-primary" />
                      <p className="text-sm font-medium">{selectedFile.name}</p>
                      <p className="mt-0.5 text-xs text-muted-foreground">
                        {formatBytes(selectedFile.size)} · Click to replace
                      </p>
                    </>
                  ) : (
                    <>
                      <CloudUpload className="mb-2 h-8 w-8 text-muted-foreground" />
                      <p className="text-sm font-medium">Choose an audio or video recording</p>
                      <p className="mt-0.5 text-xs text-muted-foreground">
                        MP3, WAV, M4A, OGG, FLAC, MP4, WebM, MOV, AVI
                      </p>
                    </>
                  )}
                  <input
                    id="interview-file"
                    type="file"
                    accept={ALLOWED_MEDIA_EXTS.join(",")}
                    className="sr-only"
                    onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
                  />
                </label>
                {fileError ? <p className="text-xs text-destructive">{fileError}</p> : null}
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="upload-job-role">Job Role</Label>
                  <Input id="upload-job-role" {...register("job_role")} />
                  {errors.job_role ? (
                    <p className="text-xs text-destructive">{errors.job_role.message}</p>
                  ) : null}
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="upload-exp-level">Experience Level</Label>
                  <Select id="upload-exp-level" {...register("experience_level")}>
                    <option value="junior">Junior</option>
                    <option value="mid">Mid-level</option>
                    <option value="senior">Senior</option>
                    <option value="lead">Lead / Staff</option>
                  </Select>
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="upload-cand-name">
                    Candidate Name {user?.role === "interviewer" ? "*" : "(Optional)"}
                  </Label>
                  <Input
                    id="upload-cand-name"
                    placeholder="Jordan Taylor"
                    {...register("candidate_name")}
                  />
                  {errors.candidate_name ? (
                    <p className="text-xs text-destructive">{errors.candidate_name.message}</p>
                  ) : null}
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="upload-cand-email">
                    Candidate Email {user?.role === "interviewer" ? "*" : "(Optional)"}
                  </Label>
                  <Input
                    id="upload-cand-email"
                    type="email"
                    placeholder="candidate@example.com"
                    {...register("candidate_email")}
                  />
                  {errors.candidate_email ? (
                    <p className="text-xs text-destructive">{errors.candidate_email.message}</p>
                  ) : null}
                </div>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="upload-mode">Upload Transfer Mode</Label>
                <Select id="upload-mode" {...register("upload_mode")}>
                  <option value="presigned">Direct S3 Presigned PUT + Verification</option>
                  <option value="multipart">Backend Streaming Multipart Fallback</option>
                </Select>
              </div>

              {isStaff ? (
                <div className="rounded-lg border border-border bg-muted/40 p-3.5 text-sm">
                  <label className="flex cursor-pointer items-start gap-2.5">
                    <input
                      type="checkbox"
                      className="mt-1 h-4 w-4 rounded border-input"
                      {...register("candidate_consent")}
                    />
                    <span>
                      <span className="font-medium">Confirm Candidate Recording Consent</span>
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        {user?.role === "interviewer"
                          ? "Uploading an interview on behalf of a candidate automatically assigns you as lead_interviewer and generates an audit log."
                          : "Confirm informed consent has been recorded before uploading candidate media."}
                      </span>
                    </span>
                  </label>
                  {errors.candidate_consent ? (
                    <p className="mt-1.5 text-xs text-destructive">
                      {errors.candidate_consent.message}
                    </p>
                  ) : null}
                </div>
              ) : null}

              {isSubmitting ? (
                <div className="space-y-1.5 rounded-lg border border-border bg-muted/30 p-3">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium">{stageLabel || "Uploading..."}</span>
                    <span className="tabular-nums">{uploadPct}%</span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full bg-primary transition-all duration-200"
                      style={{ width: `${uploadPct}%` }}
                    />
                  </div>
                </div>
              ) : null}

              <div className="flex items-center justify-between pt-2">
                <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                  <ShieldCheck className="h-3.5 w-3.5 text-primary" />
                  Server validates magic bytes &amp; size limits
                </span>
                <Button type="submit" disabled={isSubmitting}>
                  {isSubmitting ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Uploading...
                    </>
                  ) : (
                    <>
                      <CloudUpload className="h-4 w-4" />
                      Upload Recording
                    </>
                  )}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
