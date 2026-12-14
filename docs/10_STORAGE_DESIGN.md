# 10 — Storage Design (AWS S3 & Media Lifecycle)

> **Current Prototype State**: Local filesystem directories (`backend/uploads/`, `backend/uploads/resumes/`, `backend/outputs/`) with unbounded `await file.read()` into memory, orphaned `_audio.wav` files, and leaked `tempfile.mkdtemp` frame directories.  
> **Target State**: **AWS S3** (MinIO/LocalStack in local Docker dev) with presigned direct browser uploads, streaming multipart legacy proxy, server-side encryption, and automated lifecycle cleanup.

---

## 1. S3 Bucket & Object Key Layout

Single encrypted bucket per environment (e.g., `iars-prod-media-<account>`), organized by deterministic key prefixes:

```text
s3://iars-<env>-media/
├── interviews/{yyyy}/{mm}/{interview_id}/raw/{session_id}{ext}       # Original uploaded audio/video
├── interviews/{yyyy}/{mm}/{interview_id}/derived/audio.wav           # Temporary extracted 16kHz WAV (short TTL)
├── resumes/{yyyy}/{mm}/{user_id}/{resume_id}{ext}                    # Uploaded candidate resumes
└── exports/{yyyy}/{mm}/{interview_id}/report_v{version}.pdf          # Generated PDF report exports
```

- **Why `{interview_id}` + `{yyyy}/{mm}` partitioning?** Avoids hot-partition issues, simplifies GDPR/interview deletion by prefix, and enables targeted S3 Lifecycle rules.

---

## 2. Interview Upload Workflow Diagram

```mermaid
sequenceDiagram
    actor User as Candidate / Recruiter
    participant SPA as React SPA
    participant API as FastAPI API
    participant PG as PostgreSQL (interviews)
    participant S3 as AWS S3

    User->>SPA: Select interview audio/video file
    SPA->>SPA: Client-side check (extension + size <= 500 MB)
    SPA->>API: POST /api/v1/interviews/presign {filename, content_type, file_size_bytes, job_role}
    API->>API: Validate extension, content_type, size limit
    API->>PG: INSERT interviews (status='pending_upload', s3_key)
    API->>S3: Generate Presigned PUT URL (TTL 15 min, Content-Type & Content-Length signed)
    S3-->>API: Presigned URL
    API-->>SPA: 201 Created {session_id, interview_id, upload_url, expires_in}

    SPA->>S3: PUT upload_url (Direct stream to S3, progress bar)
    S3-->>SPA: 200 OK (ETag)

    SPA->>API: POST /api/v1/interviews/upload {session_id} (Confirm upload)
    API->>S3: HeadObject(s3_key) verify object exists & size matches
    S3-->>API: Object metadata (ETag, ContentLength)
    API->>PG: UPDATE interviews SET status='uploaded'
    API-->>SPA: 200 OK (Ready for analysis)
```

*(Note: Legacy `POST /api/upload/` preserves direct `multipart/form-data` upload by streaming chunks from FastAPI via `boto3` multipart upload to S3 without loading the entire file into RAM.)*

---

## 3. Validation, Limits & Security Controls

| Control | Interview Media | Resumes |
|---|---|---|
| **Allowed Extensions** | `.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, `.mp4`, `.webm`, `.mov`, `.avi` | `.pdf`, `.docx`, `.txt` |
| **Max File Size** | `500 MB` (chunked for Whisper > 24 MB) | `10 MiB` (`10,485,760` bytes) |
| **Magic-Byte Verification** | API inspects header bytes (`read_object_range` / first stream chunk) against container signatures before confirming upload; worker verifies full streams in Phase 5 | API verifies PDF `%PDF-` signature, DOCX OOXML `PK\x03\x04` container + ZIP entry bounds, and rejects binary/script prefixes in `.txt` |
| **Encryption at Rest** | SSE-S3 (`AES256`) or SSE-KMS (`aws:kms`) enforced by bucket policy | SSE-S3 / SSE-KMS |
| **Public Access** | **Block All Public Access = ON**; downloads only via short-lived (5 min) presigned GET URLs | **Block All Public Access = ON** |
| **Transport** | Bucket policy denies non-HTTPS (`aws:SecureTransport == false`) | Bucket policy denies non-HTTPS |

---

## 4. Retention & Lifecycle Policies

1. **`pending_upload` Abandonment**: Celery `maintenance` beat job sweeps `interviews` stuck in `pending_upload` older than `2 hours`, marks them `deleted`, and cleans up any partial S3 multipart uploads.
2. **Derived Artifacts (`derived/`)**: S3 Lifecycle rule expires intermediate extracted audio after **7 days** (or workers delete immediately after analysis completes).
3. **Soft Delete Purge**: When `DELETE /api/v1/interviews/{session_id}` runs, `interviews.deleted_at` is stamped immediately and Phase 3 invokes `S3StorageService.delete_object()` directly. In Phase 4, this will be reinforced with an asynchronous Celery `s3_purge` outbox task to clean up derived prefixes and retry transient S3 errors.
4. **S3 Versioning & Glacier**: Production bucket enables versioning with noncurrent version expiration after 30 days.
