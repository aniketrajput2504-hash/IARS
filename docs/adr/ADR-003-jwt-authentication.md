# ADR-003: JWT Access Tokens with Rotated Refresh Tokens

- **Status**: Accepted (Phase 0 Target Architecture)
- **Date**: 2026-12-11
- **Decision Makers**: Senior Software Architect, Project Owner

---

## Context

The existing prototype has **no authentication** (`backend/main.py` exposes all `/api/*` routes publicly with `allow_origins=["*"]`). In production, the system handles sensitive candidate PII (audio/video recordings, transcripts, resumes, evaluation scores, emails) and requires role-based access control across `admin`, `recruiter`, `interviewer`, and `candidate` roles.

We need an authentication mechanism compatible with:
- A React SPA browser client and automated API clients.
- Stateless horizontal scaling of FastAPI instances.
- Immediate revocation capability for compromised sessions or user deactivation.

## Decision

We will implement **short-lived JWT Access Tokens (15-minute TTL)** paired with **opaque, database-backed Refresh Tokens (7-day TTL) with automatic rotation and reuse detection**, backed by **Argon2id** password hashing.

- Access tokens contain `sub` (user UUID), `role`, `jti` (UUID), `iat`, `exp`, `iss`, and `aud`.
- Refresh tokens are cryptographically random opaque tokens stored as **SHA-256 hashes** in the `refresh_tokens` PostgreSQL table, grouped by `family_id`.
- Refreshing exchanges the current refresh token for a new pair and marks the previous token rotated. If an already-rotated token is replayed (theft detection), the entire `family_id` is immediately revoked.
- Active logout and admin user deactivation revoke `refresh_tokens` and add the current access token `jti` to a Redis denylist until its short TTL expires.

## Alternatives Considered

| Option | Pros | Cons | Why Rejected |
|---|---|---|---|
| **Server-side Redis Sessions Only (Cookie-based)** | Instant revocation, simple server state | Requires Redis lookup on every API request; less ergonomic for non-browser API consumers/webhooks | Short-lived JWT avoids DB/Redis hit on normal reads while Redis JTI denylist covers emergency revocation |
| **Long-lived Stateless JWTs (no refresh tokens)** | Zero DB state | Cannot revoke compromised tokens before expiration without full denylist | Security risk unacceptable for PII/hiring platform |
| **External IdP Only (Auth0/Cognito)** | Offloads password storage | Adds external vendor dependency/cost and complicates local offline Docker dev | Standard local JWT+Argon2id can later be extended with OIDC/SSO if enterprise clients require it |

## Consequences

### Positive
- Fast stateless verification of access tokens on API requests; full DB-backed control over session lifetimes via refresh tokens.
- Reuse detection mitigates refresh-token theft.
- Argon2id provides memory-hard resistance against GPU/ASIC offline brute-force attacks.

### Negative & Mitigations
- **Risk**: XSS vulnerability in React SPA could expose tokens if stored in `localStorage`.  
  **Mitigation**: Deliver refresh tokens in `HttpOnly`, `Secure`, `SameSite=Lax` cookies; keep access tokens in memory only.
- **Risk**: Up to 15-minute window after role change or deactivation before access token expires.  
  **Mitigation**: Maintain a Redis `revoked_jti` / `user_revoked_after` check on sensitive mutations and user deactivation.
