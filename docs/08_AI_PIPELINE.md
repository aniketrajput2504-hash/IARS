# 08 — AI Processing Pipeline Design

> **Phase 5 Status**: **Implementation Complete — Live Infrastructure, FFmpeg & Provider Verification Pending**  
> All prototype defects documented during Phase 0 have been resolved cleanly across modular-monolith adapters (`backend/app/modules/ai_pipeline/`) and restored compatibility wrappers (`backend/services/analyzer.py`, `audio_metrics.py`, `emotion_detector.py`, `transcription.py`, `utils/video_utils.py`).

---

## 1. Phase 5 AI Processing Sequence

```mermaid
sequenceDiagram
    participant Worker as Celery Worker (execute_interview_analysis_job)
    participant Orch as AnalysisWorkflowOrchestrator
    participant DB as PostgreSQL (Task / Interview / Transcript / Metric / Report)
    participant S3 as AWS S3 / MinIO
    participant Media as FFmpeg / ffprobe (MediaProcessorService)
    participant Groq as Groq Whisper (whisper-large-v3)
    participant Metrics as DeterministicMetricsService
    participant Gemini as Google Gemini (google-genai / gemini-2.5-flash)
    participant PDF as ReportLab PDF Builder

    Worker->>DB: Atomic claim (status IN queued/retrying -> processing, lease_expires_at)
    Worker->>Orch: run(AnalysisPipelineInput)
    Orch->>DB: load_checkpoint(media_version, whisper_model, metrics_algo, prompt, rubric)

    alt Compatible Transcript Checkpoint Missing
        Orch->>S3: download_media (streaming into isolated job_dir, size capped)
        Worker->>DB: progress 10% (media_downloaded)
        Orch->>Media: magic-byte + ffprobe validation + 16kHz mono WAV + <=24MB chunking
        Worker->>DB: progress 20% (audio_extraction)
        Orch->>Groq: verbose_json segment transcription (+ bounded retries on 429/5xx/timeout)
        Orch->>Groq: merge_chunk_transcripts (offset shift + overlap word dedup)
        Orch->>DB: Lease-checked upsert transcripts row + checkpoint metadata
    end
    Worker->>DB: progress 50% (transcription)

    alt Compatible Metrics Checkpoint Missing
        Orch->>Metrics: Compute WPM, speaking_duration, fillers, TTR, timestamp-only pauses
        Orch->>DB: Lease-checked upsert metrics row + _checkpoint
    end
    Worker->>DB: progress 65% (communication_metrics)

    Orch->>Gemini: Analyze sanitized <UNTRUSTED_INTERVIEW_TRANSCRIPT> + rubric v1.0 + Pydantic schema
    Worker->>DB: progress 85% (ai_scoring)

    Orch->>PDF: build_canonical_report_payload + XML-escaped PDF bytes
    Worker->>DB: progress 95% (report_generation)
    Orch->>S3: Upload private PDF export (interviews/.../exports/report_vN.pdf)
    Orch->>DB: Re-verify lease + deleted_at IS NULL -> INSERT reports row
    Worker->>DB: Re-verify lease & interview active -> UPDATE tasks completed (100%)
    Note over Worker,Media: TemporaryDirectory cleanup always executes in finally block
```

---

## 2. Failure Recovery & Concurrency Workflow

```mermaid
flowchart TD
    Fail["Error or Crash During Stage"] --> Classify{"Error Class?"}
    Classify -- "StaleWorkerError (lease lost / overtaken)" --> AbortStale["Abort immediately; return skipped (never overwrite newer worker)"]
    Classify -- "Interview deleted_at IS NOT NULL" --> CancelTask["Cancel task & clean up temp/S3 PDF; return skipped"]
    Classify -- "PermanentTaskError (disguised file, no audio, 0s, 401/403/404)" --> PermFail["Mark task=failed, interview=failed, publish DLQ"]
    Classify -- "TransientTaskError (Groq/Gemini 429/5xx, timeout, S3 outage)" --> Attempts{"attempt_count < max_attempts (3)?"}
    Attempts -- "Yes" --> Backoff["Set status=retrying -> queued + exponential backoff with jitter"]
    Backoff --> Resume["Next retry loads load_checkpoint(); reuses compatible Transcript/Metric"]
    Attempts -- "No" --> Exhausted["Mark task=dead_lettered, interview=failed, publish DLQ"]
    Crash["Hard Worker Crash (SIGKILL)"] --> LeaseExp["lease_expires_at elapses -> Maintenance stuck-task reaper re-queues cleanly"]
```

---

## 3. Component Implementation & Deterministic Metric Formulas

### 3.1 Media Validation & FFmpeg Processing (`P5-T1`, `ai_pipeline/media.py`)
- **Fixes Baseline `duration_seconds: 0.0` Bug**: `MediaProcessorService.validate_and_probe` sniffs container magic bytes (`sniff_media_format`), rejects disguised payloads (`HTML`, `PDF`, `ELF`, `MZ`, `ZIP`), runs `ffprobe` (`shell=False`, configurable `FFPROBE_TIMEOUT_SECONDS=30`), requires at least one audio stream, enforces positive finite duration `<= AI_MAX_MEDIA_DURATION_SECONDS`, and fixes `services/audio_metrics.py` `pydub` silent `0.0` fallback.
- **Audio Normalization & Configurable Chunking**: Extracts `pcm_s16le` 16 kHz mono WAV (`FFMPEG_TIMEOUT_SECONDS=300`). When WAV exceeds `WHISPER_MAX_CHUNK_BYTES` (default 24 MB, validated `<= 25 MB` Groq ceiling), splits into overlapping chronological slices (`WHISPER_CHUNK_OVERLAP_SECONDS=2.0`) and enforces `AI_MAX_TEMP_BYTES` with guaranteed cleanup on success, retry, or failure.

### 3.2 Groq Whisper Transcription (`P5-T2`, `ai_pipeline/transcription.py`)
- **Provider & Model**: Groq `whisper-large-v3` (`WHISPER_PROVIDER=groq`, `WHISPER_MODEL=whisper-large-v3`), lazy client initialization (`GROQ_API_KEY`), explicit `verify_model_available()`, `response_format="verbose_json"`, `timestamp_granularities=["segment"]`.
- **Reassembly & Overlap Deduplication**: `merge_chunk_transcripts` offsets segment timestamps by chunk start time, resolves overlap midpoint boundaries, strips duplicated boundary words up to 12 tokens, preserves authentic detected `language`, never fabricates missing timestamps, and handles empty/silent recordings explicitly (`is_silent=True`).

### 3.3 Deterministic Communication Metrics & Emotion Guardrail (`P5-T3`, `ai_pipeline/metrics.py`, `services/emotion_detector.py`)

| Metric Field | Formula | Unit | Unavailability / Guardrail |
|---|---|---|---|
| `total_recording_duration_seconds` | Authoritative `ffprobe` duration | Seconds | `0.0` only if duration unavailable; invalid media rejected at probe |
| `speaking_duration_seconds` | Sum of merged Whisper `[start, end]` segment intervals | Seconds | `None` (unavailable) if segment timestamps are absent |
| `speech_pace_wpm` | `(word_count / total_recording_duration_seconds) * 60` | Words / min | `None` in JSON (`0.0` in float column) if recording duration `<= 0` |
| `speaking_pace_wpm` | `(word_count / speaking_duration_seconds) * 60` | Words / min | `None` if `speaking_duration_seconds` unavailable or `<= 0` |
| `filler_rate_pct` | `(total_filler_words / word_count) * 100` | Percent | `None` in JSON (`0.0` in float column) if `word_count == 0` |
| `filler_frequency_per_min` | `(total_filler_words / total_recording_duration_seconds) * 60` | Fillers / min | `None` if duration `<= 0` |
| `pause_count` / `avg_pause_duration_seconds` | Consecutive inter-segment silence gaps `>= 0.5s` (`total / count`) | Count / sec | **Unavailable (`None`)** when `< 2` timestamped segments exist (never estimated from `...` or `--`) |
| `vocabulary_ttr` | `unique_lexical_words / total_lexical_words` | Ratio `[0, 1]` | `None` if lexical words == 0; Unicode-safe word tokenizer |

- **Emotion Guardrail**: `ENABLE_EMOTION_DETECTION=false` by default; deprecated `google-generativeai` & `mkdtemp` leaks removed from `services/emotion_detector.py`. Emotion, accent, facial expression, and inferred personality are strictly excluded from candidate suitability scoring.

### 3.4 Restored & Upgraded Gemini Analyzer (`P5-T4`, `ai_pipeline/scorer.py`, `ai_pipeline/prompts.py`, `services/analyzer.py`)
- Restored `analyze_transcript()` replacing overwritten Anthropic `match_resume_to_role` code (`anthropic` dependency removed from `analyzer.py`).
- Standardizes on `google-genai` (`GEMINI_MODEL=gemini-2.5-flash` configurable, `GEMINI_PROMPT_VERSION=v1.0`, `RUBRIC_VERSION=rubric-v1.0`) with `response_mime_type="application/json"` and strict `GeminiAnalysisOutput` Pydantic schema validation (`scores` 1–10 across 8 dimensions, `overall_score` 0–100, `technical_assessment`, `communication_feedback`, `answer_relevance`, `supporting_evidence`, `assessment_limitations`).
- **Safety**: Transcript wrapped in `<UNTRUSTED_INTERVIEW_TRANSCRIPT>` with tag-breakout neutralization (`</untrusted_`), zero credentials/PII sent to prompts or logged, bounded retries on `429`/`5xx`/timeouts/invalid JSON, latency tracked in milliseconds, and explicit advisory disclaimer (`requires_human_review=True`).

### 3.5 Canonical Report & Private S3 PDF Export (`P5-T5`, `ai_pipeline/report_builder.py`, `ai_pipeline/persistence.py`)
- Generates both structured JSON reports and pure-Python `reportlab` PDF exports (all untrusted dynamic text escaped via `xml.sax.saxutils.escape`).
- Uploads PDFs privately to `interviews/{yyyy}/{mm}/{interview_id}/exports/report_v{version}.pdf` before committing canonical `Report` rows, with compensating S3 delete on DB failure and S3 prefix purge on interview deletion.
