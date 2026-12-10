# 06 — Authentication Design

> **Current Prototype State**: **None**. All endpoints in `backend/main.py` are completely unauthenticated.  
> **Target State**: **Argon2id** password hashing + short-lived **JWT Access Tokens** (15 min) + **database-backed opaque Refresh Tokens** (7 days) with rotation and reuse detection.

---

## 1. Password Hashing Standard (Argon2id)

- **Library**: `argon2-cffi` (`PasswordHasher`)
- **Parameters**:
  - Algorithm: `Argon2id` (hybrid data-independent & data-dependent memory-hard)
  - `time_cost = 3`
  - `memory_cost = 65536` (64 MiB)
  - `parallelism = 2`
  - `hash_len = 32`, `salt_len = 16`
- **Password Policy**:
  - Minimum length: 12 characters, maximum 128 characters (prevents DoS hashing giant payloads).
  - Transparent re-hashing on login (`ph.check_needs_rehash`) if parameters are upgraded in future phases.
  - Timing-safe verification; dummy Argon2id check executed for non-existent emails on login to mitigate user enumeration via response timing.

---

## 2. Token Architecture

### 2.1 Access Token (JWT)
- **Signing Algorithm**: `RS256` (asymmetric RSA-2048 keypair in production, managed via AWS Secrets Manager / rotation) or `HS256` (256-bit secret in local dev).
- **TTL**: `900` seconds (15 minutes).
- **Required Claims**:
  - `sub`: User UUID (`str(user.id)`)
  - `role`: User role (`admin | recruiter | interviewer | candidate`)
  - `jti`: Unique token UUID (used for Redis denylist on logout/revocation)
  - `iss`: `"iars-api"`
  - `aud`: `"iars-clients"`
  - `iat`, `exp`: Issued-at and expiration Unix timestamps

### 2.2 Refresh Token (Opaque + Rotated)
- **Format**: 48-byte `secrets.token_urlsafe(48)` opaque string.
- **Storage**: Only its `SHA-256` hex digest is stored in `refresh_tokens.token_hash`. Raw token is never persisted server-side.
- **TTL**: `604800` seconds (7 days).
- **Transport**: `HttpOnly; Secure; SameSite=Lax; Path=/api/v1/auth` cookie for the React SPA (prevents XSS token exfiltration); JSON body fallback optional for non-browser CLI/service clients if explicitly enabled.
- **Token Family & Theft Detection**:
  - Login starts a new `family_id` (UUID).
  - Refreshing marks the old token `revoked_at = now()`, sets `replaced_by_id`, and issues a new token in the same `family_id`.
  - If a previously rotated/revoked token is presented again, **all tokens sharing `family_id` are immediately revoked**, an `audit_logs` security alert (`auth.refresh.reuse_detected`) is recorded, and `401 TOKEN_INVALID` is returned.

---

## 3. Authentication Sequence Diagram

```mermaid
sequenceDiagram
    actor User
    participant SPA as React SPA
    participant API as FastAPI Auth Router
    participant Redis as Redis Cache / RateLimiter
    participant PG as PostgreSQL (users, refresh_tokens)

    User->>SPA: Enter email + password
    SPA->>API: POST /api/v1/auth/login
    API->>Redis: Check rate limit (IP + email)
    Redis-->>API: Allowed
    API->>PG: SELECT user by lower(email)
    PG-->>API: User record (Argon2id hash, role, is_active)
    API->>API: Verify password via Argon2id
    API->>PG: INSERT refresh_tokens (SHA-256 hash, new family_id)
    API->>PG: INSERT audit_logs (auth.login.success)
    API-->>SPA: 200 OK {access_token, user} + Set-Cookie(refresh_token)

    Note over SPA,API: Subsequent API calls use Bearer access_token in memory
    SPA->>API: GET /api/v1/interviews (Authorization: Bearer JWT)
    API->>API: Verify JWT signature, exp, iss, aud
    API->>Redis: Check jti not in denylist
    Redis-->>API: Not revoked
    API-->>SPA: 200 OK (Interviews payload)

    Note over SPA,API: Access token expires after 15 minutes
    SPA->>API: POST /api/v1/auth/refresh (HttpOnly Cookie)
    API->>PG: Lookup SHA-256(refresh_token)
    alt Token valid & unrevoked
        API->>PG: Revoke old token & insert rotated token (same family_id)
        API-->>SPA: 200 OK {new access_token} + Set-Cookie(new refresh_token)
    else Token already revoked (Replay / Theft)
        API->>PG: Revoke ALL tokens in family_id
        API->>PG: INSERT audit_logs (auth.refresh.reuse_detected)
        API-->>SPA: 401 Unauthorized (TOKEN_INVALID)
    end
```

---

## 4. Logout & Forced Revocation

- **User Logout (`POST /api/v1/auth/logout`)**:
  1. Revokes the presented refresh token's `family_id` in PostgreSQL.
  2. Writes `revoked_jti:{jti}` into Redis with TTL = remaining access token lifetime (`exp - now`).
  3. Clears the `refresh_token` cookie.
- **Admin Deactivation / Role Downgrade (`PATCH /api/v1/users/{user_id}`)**:
  1. Revokes all active `refresh_tokens` for `user_id`.
  2. Sets `user_revoked_before:{user_id}` timestamp in Redis (TTL 900s) so even existing un-expired access JWTs issued before that timestamp are rejected immediately.
