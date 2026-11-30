# Supabase OAuth authentication

The API delegates identity and OAuth provider configuration to Supabase Auth. The
API never stores passwords, provider tokens, or OAuth identity data in
`public.users`; that table is an application profile keyed by the same UUID as
`auth.users`.

## Required environment variables

```dotenv
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_ANON_KEY=<publishable-anon-key>
SUPABASE_OAUTH_REDIRECT_URL=http://localhost:8000/v1/auth/callback
SUPABASE_OAUTH_STATE_SECRET=<random-32-byte-secret>
SUPABASE_OAUTH_PROVIDERS=google,github
```

Configure the exact redirect URL in Supabase Dashboard -> Authentication -> URL
Configuration and configure each provider in Authentication -> Providers.
`SUPABASE_OAUTH_STATE_SECRET` signs a short-lived state value and must be the
same across API instances. Do not use the service-role key in the API.

Token verification also requires either:

```dotenv
SUPABASE_JWKS_URL=https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json
# or, for legacy HS256 projects:
SUPABASE_JWT_SECRET=<legacy-jwt-secret>
SUPABASE_JWT_AUDIENCE=authenticated
SUPABASE_JWT_ISSUER=https://<project-ref>.supabase.co/auth/v1
```

Prefer JWKS for projects using asymmetric signing keys. Access tokens are sent
as `Authorization: Bearer <access-token>`.

## Endpoints

- `GET /v1/auth/oauth/{provider}` starts OAuth, sets short-lived HttpOnly
  PKCE verifier and signed-state cookies, and returns an authorization URL.
- Supabase redirects to `GET /v1/auth/callback?code=...&state=...`. Supabase
  controls the callback's `state` parameter; the API validates its own signed
  state cookie against the PKCE verifier cookie, then exchanges the
  authorization code, verifies the returned Supabase access token, idempotently
  synchronizes `public.users`, and returns the access/refresh token pair.
- `GET /v1/auth/me` verifies the bearer token and returns the application
  profile. It is protected and is the recommended session verification probe.

The callback returns tokens because this backend is the OAuth callback target.
Keep the OAuth start and callback on the same host (`localhost` or `127.0.0.1`)
so the browser sends the host-scoped PKCE cookie on callback. For a browser-only
flow, prefer a frontend callback and keep refresh tokens in secure storage.

## Database alignment

The deployed base schema is `supabase/migrations/Arkavidia.sql`. Apply the
team RBAC extension after it:

```text
supabase/migrations/Arkavidia.sql
supabase/migrations/20261130000000_team_rbac.sql
```

The repository upsert is idempotent and keeps `public.users` linked to the
Supabase Auth UUID. The local canonical migration remains available for the
existing offline integration harness, but it must not be applied together with
`Arkavidia.sql` on the same database.
