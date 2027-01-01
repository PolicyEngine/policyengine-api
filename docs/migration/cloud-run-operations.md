# Cloud Run Operations (living reference)

This is the single living reference for how API v1's Cloud Run deployments work. It is
edited in place whenever behavior changes. Per-stage records (bootstrap commands,
acceptance-check evidence, one-off measurements) are append-only documents under
`history/` and
are never updated to match later reality.

Configuration **values** live in two layers, both source of truth for their scope:
`.github/scripts/cloud_run_env.sh` holds the defaults (CPU, memory, runtime shape,
secrets, service names), and **per-job `env:` pins in `.github/workflows/push.yml`
override them per track** (e.g. production `CLOUD_RUN_MAX_INSTANCES`). To change what a
track deploys, edit the job pin, not just the default — job pins win. Values are
intentionally not duplicated here; this document explains the **semantics**.

## Topology

- The public host `api.policyengine.org` is served by the external HTTPS load
  balancer. Its URL map sends requests through `bs-cloud-run` and the regional
  serverless network endpoint group to the production Cloud Run service.
- Two Cloud Run services in `policyengine-api` / `us-central1`:
  - **`policyengine-api`** — the production candidate. Every push to master deploys a
    tagged `--no-traffic` revision (`stage3-prod-*`). CI resolves the tag once, tests
    its exact revision, then assigns the stable service URL to that revision after
    integration tests.
  - **`policyengine-api-staging`** — the staging track's service (split from the
    production service in migration PR 4, Stage 1). Staging jobs pin
    `CLOUD_RUN_SERVICE: policyengine-api-staging`; unit tests enforce that every
    service-targeting Cloud Run job carries an explicit pin and that no staging job can
    touch production traffic.
- The Docker image name is decoupled from the service name (`CLOUD_RUN_IMAGE_NAME`):
  production reuses the image built by the staging track, so both tracks push and pull
  `policyengine-api:<sha>` regardless of service.

## Startup behavior

The app import is slow (measured container boot p50 171.5s / p95 215.2s over 7 days,
~161–168s on cpu-boosted revisions; dominated by `policyengine_api/country.py`
instantiating five country packages — see
[`history/pr4-stage2-runtime-timing.md`](history/pr4-stage2-runtime-timing.md)) and
Cloud Run hard-caps total startup-probe time at 240s — the default TCP probe already
sits at that cap, and **no probe configuration can extend it**. Two mitigations are
therefore built in:

- `gcp/cloud_run/start.sh` runs **gunicorn with `uvicorn.workers.UvicornWorker` and no
  `--preload`**: the gunicorn master binds the listen socket in milliseconds (satisfying
  the startup probe immediately), and the import happens in the worker after fork.
  `--timeout 0` is required — a worker mid-import does not heartbeat, and gunicorn's
  default 30s watchdog would kill it. `--keep-alive 5` and `--forwarded-allow-ips '*'`
  preserve the previous uvicorn keep-alive and proxy-header behavior. Worker recycling
  (`--max-requests`) is deliberately NOT enabled: with 2 workers and a multi-minute
  re-import that runs without cpu-boost (and CPU-throttled at idle), recycling risks
  correlated zero-ready-worker windows; it needs its own qualification before adoption.
- Candidate deploys set `--cpu-boost` to shorten the import (instance startup only).
- `start.sh` also loads the gunicorn settings module `policyengine_api.gunicorn_config`
  (`--config python:policyengine_api.gunicorn_config`). Its hooks, in
  `policyengine_api/gunicorn_worker_exits.py`, make the master write an ERROR record
  through policyengine-observability when a signal ends a worker unexpectedly, such as
  the kernel's out-of-memory SIGKILL, so the daily telemetry error report sees worker
  kills. See "Worker exits" in `docs/engineering/skills/observability.md`.

## Runtime shape and scaling (from the Stage 2 qualification)

Values measured and justified in
[`history/pr4-stage2-runtime-timing.md`](history/pr4-stage2-runtime-timing.md):

- **`WEB_CONCURRENCY=2`** — the engine is GIL-bound; two worker processes materially
  outperform one on the 4-vCPU instance. Set via the deploy script's env vars.
- **`--concurrency 6`** — admission control is what keeps the two-worker instance
  memory-safe in 16Gi; excess load queues at the platform and fails as client timeouts
  rather than dying in-instance. Raised from the original 4 on 2026-07-21 (re-qualified
  by a dedicated 30-min soak — memory peaked 61%, zero OOM/5xx; see the 2026-07-21
  amendment in `history/pr4-stage2-runtime-timing.md`) to stop bot-burst scale-out
  churn: the autoscaler targets ~60% of concurrency, so c4 spawned instances at ~2.4
  sustained concurrent requests. **Both knobs are pinned explicitly on every deploy**:
  gcloud inherits unspecified template fields (a mid-campaign CI deploy once shipped an
  inherited test concurrency), and `--concurrency default` resolves to the *platform*
  default (640), not the historical 80.
- **`--startup-probe httpGet.path=/health` — pinned on every deploy.**
  Cloud Run's default is a *TCP* probe, which passes the instant gunicorn's master
  binds the port, long before a worker finishes importing (the import runs
  post-fork; `--preload` is deliberately unset). Cloud Run therefore treated a
  booting instance as "started" and routed live traffic onto it, where requests
  queued until the 300s timeout — the "no available instance" 500s and 504s seen on
  scale-out bursts. Probing `/health` over HTTP makes Cloud Run withhold
  traffic until the app can actually serve. (The probe used `/readiness-check`
  until that route and `/liveness-check` were removed; `/health` now has the
  readiness behaviour.)

  **Sizing it is constrained by measured boot times.** Boot-to-ready across 48
  boots over 7 days (2026-07-14→21), measured from each instance's
  `Starting gunicorn` to its last `Application startup complete`:

  | p50 | p90 | p95 | max |
  |---|---|---|---|
  | 201s | 371s | 417s | 503s |

  The tail is worst under CPU contention — i.e. during the very bursts that trigger
  scale-out. (Stage 2's "~161s import" measures only the import step on an
  uncontended instance; it is **not** boot-to-ready and must not be used to size
  this.)

  Cloud Run caps `failureThreshold x periodSeconds` at 240s **and**
  `initialDelaySeconds` at 240s, and shuts the container down past their sum. We run
  `initialDelaySeconds 240 + 24 x 10s = 480s` — the platform maximum.

  Boot-to-ready is now the ~371s p90 import **plus** the startup warmup (below), so
  every boot exceeds 240s. A high `initialDelaySeconds` therefore no longer delays
  any real scale-out — the earlier reason for keeping it low (holding sub-240s boots
  to a full 240s; see the import-only distribution above) no longer applies, because
  no boot is that fast. Sizing to the 480s maximum minimises killed-and-retried
  boots, which are the costly failure (a killed boot loses its whole boot plus a
  retry and fails a CI deploy).

  Be clear-eyed about what this buys: the warmup consumes most of the headroom the
  wider window adds. p90 boot-to-ready rises from ~371s (import only) to ~420s
  (import + warmup), so the slack under the ceiling stays ~60s — roughly what it was
  at 420s before — and the **far tail can still exceed 480s and be killed-and-retried**.
  We are now at the platform ceiling; the only remaining lever is cutting boot time
  itself (prebuilding the tax-benefit system into the image — see below), not a wider
  probe window.

  **Startup warmup — why readiness depends on more than the import.** Building the
  tax-benefit systems at import does not compile the per-simulation machinery
  (parameter-tree materialisation, the formula graph). The **first** calculate on a
  fresh worker paid that cost — measured at ~121s — and the readiness check returned
  200 before it, so the probe (and health checks, and smoke tests) saw a "ready"
  instance whose first real request still took two minutes.
  `policyengine_api.warmup.run_startup_warmup` now runs a throwaway calculate per
  country (default US; override with `POLICYENGINE_API_WARMUP_COUNTRIES`, disable
  with `POLICYENGINE_API_STARTUP_WARMUP=0`) from `asgi.py` before the worker serves,
  and `/health` returns 503 until it completes, or while the runtime
  configuration is invalid (`policyengine_api.readiness`). Verified locally: after the warmup a cold
  test-payload calculate drops from ~121s to ~10s. This is the fix for the note that
  used to live here — deferring the build lazily relocated the cost onto the first
  request, where readiness lied; warming it at startup pays the cost off the request
  path and makes readiness honest, at the cost of a longer (but bounded) boot.

  The lasting fix is still cutting boot time: **~82% of the import is constructing
  the US tax-benefit system** (`policyengine_api.country` builds all five countries
  at import; US alone is ~90% of that, and `CountryTaxBenefitSystem()` is ~91% of the
  per-country cost). Baking a prebuilt system into the image would shrink both the
  import and the warmup and let the window come back down.
- **Scaling pins live in `push.yml` per job**: production `max-instances 8`, staging
  `min 0 / max 1`. Production was `max-instances 4` through Stage 10; it was raised to
  8 for the 100% Cloud Run cutover because at the 50/50 split the service already sat
  pinned at the ceiling of 4 during the daytime peak (`instance_count` flatlined at
  4.0), so carrying all traffic needs the extra headroom.
- **A change to the instances, workers or connection pool changes how many
  connections API v1 can hold** to API v2's database: see "Connections to API
  v2's database" below.
- **Request timeout: staging 900s, production 300s.** `cloud_run_env.sh` defaults
  `CLOUD_RUN_TIMEOUT` to 300, the deploy script passes it to `gcloud run deploy` as
  `--timeout`, and only `deploy-cloud-run-staging` pins it (`CLOUD_RUN_TIMEOUT: "900"`).
  When a request passes the timeout, Cloud Run answers 504 but the calculation goes on:
  Flask handles the request on a thread of the worker (a2wsgi's `WSGIMiddleware`), a
  closed connection does not stop that thread, and a household calculation has no
  deadline of its own, so it holds the worker's CPU and memory until it finishes. On
  2026-11-30 staging's single instance, with its two workers, was calculating app v3
  previews' households, and a reform calculation took about 600s. Every attempt answered
  504 at 300s, and the retries added calculations until gunicorn reported a worker
  killed by SIGKILL, most likely for running out of memory. 900s lets such a calculation
  answer. It does not make one faster, and a caller with a shorter limit of its own,
  such as app v3's 240s limit for a household calculation, still gives up first. Every
  deploy sets the timeout on the new revision, so a change made by hand with `gcloud`
  lasts only until the next release.
- **Warm capacity is applied by CI on every deploy as a service-level `--min`**, via
  the `CLOUD_RUN_SERVICE_MIN_INSTANCES` env (production 2, staging 0). CI keeps the
  revision-level `--min-instances 0`, because a revision-level minimum keeps a warm
  16Gi instance alive per accumulated `stage3-*` tag.

  **The flag names differ by one word and mean opposite things:** service-level
  warm capacity is `--min` (or the `run.googleapis.com/minScale` annotation on the
  *service* metadata); `--min-instances` is the *revision-level* setting and is the
  per-tag cost bomb. `--min` requires a recent gcloud (it does not exist in 461); the
  CI runners and the deploy scripts assume a current gcloud. The deploy passes both
  flags on every deploy — `--min-instances 0 --min ${CLOUD_RUN_SERVICE_MIN_INSTANCES}`
  — so the floor is asserted in code, not carried only as live service state.

  To change the floor, edit `CLOUD_RUN_SERVICE_MIN_INSTANCES` in `push.yml` (and the
  default in `cloud_run_env.sh`); the next production deploy applies it. To apply it
  out-of-band between deploys:

  ```bash
  gcloud run services update policyengine-api \
    --project policyengine-api --region us-central1 \
    --min 2
  ```

  On older gcloud, set it by exporting the service YAML and adding
  `run.googleapis.com/minScale: "2"` to the **service** `metadata.annotations`
  (never under `spec.template`), then `gcloud run services replace` — which
  requires the Cloud Resource Manager API enabled on the project:

  ```bash
  gcloud run services describe policyengine-api --project policyengine-api \
    --region us-central1 --format export > svc.yaml
  # edit ONLY metadata.annotations."run.googleapis.com/minScale", then diff to
  # confirm a single changed line before applying
  gcloud run services replace svc.yaml --project policyengine-api --region us-central1
  ```

  `replace` re-applies the whole spec and prints "Creating Revision", but Cloud Run
  deduplicates an unchanged template — the serving revision and its tag are
  preserved. Verify that: `status.latestReadyRevisionName` and the 100%-traffic
  entry should be unchanged afterwards.

  This setting was first applied before the Cloud Run traffic migration and is
  now asserted by every deployment. Verify it after configuration changes:

  ```bash
  gcloud run services describe policyengine-api \
    --project policyengine-api --region us-central1 --format yaml | grep -i minscale
  # expect a service-level minScale annotation; a minScale under
  # spec.template (revision-level) would be the per-tag cost bomb — remove it.
  ```

  **Current value: 2.** Originally set to 1 on 2026-07-08 (via the YAML-replace
  fallback, since the gcloud in use lacked `--min`), raised to 2 on 2026-07-22 by
  the same route, and codified into the deploy config on 2026-07-23 (env
  `CLOUD_RUN_SERVICE_MIN_INSTANCES`) so it is no longer live-state-only. One warm
  instance meant every
  burst beyond a single instance's capacity landed on a cold boot; two warm
  instances carry the burst during the ~161s a scaled-out instance takes to become
  ready. Cost is ~$131/month per warm instance at 4 vCPU / 16Gi (idle CPU
  $0.0000025/vCPU-s, idle memory $0.0000025/GiB-s — memory gets no idle discount and
  is ~80% of it), so trimming the memory allocation is the lever if this needs to
  get cheaper.

  Rationale: the user-facing scale-from-zero wake was measured at 282.8s — 17s under
  the 300s request timeout — so a cold start must never sit on a public request path.

Consequences to keep in mind:

- An instance is "started" when its port is bound, before the application can
  answer. The HTTP startup probe prevents Cloud Run from routing requests to
  that instance until `/health` succeeds.
- **Cold-start and readiness measurements must be taken from `/health` turning
  healthy**, not from instance start or port bind — the bind time is no longer meaningful.
- Readiness in CI is governed by `.github/scripts/health_check.sh` polling
  `/health` (defaults: 900s budget, 5s interval, 15s per-request `--max-time`;
  all env-overridable).

## Connections to API v2's database

API v1 connects to API v2's database (Supabase's PostgreSQL) through Supabase's
connection pooler, Supavisor. The pooler has two modes, at two ports of one
address, and each has its own limit on clients. These are the limits read on
2026-12-18, the same for the staging and production projects:

| Mode | Port | A client holds a database connection | Clients allowed |
|---|---|---|---|
| Session | 5432 | Until it disconnects | 15 for each database role |
| Transaction | 6543 | While a transaction runs | 200, perhaps for all roles together: the setting doesn't say |

- **API v1 uses transaction mode.** The runtime secret names port 5432, and
  `policyengine_api.data.v2.settings.transaction_mode_url` replaces the port
  when the engine is built. An earlier version of API v1, which refuses port
  6543, therefore still starts with the same secret after a rollback. In
  session mode the live version's idle connections took all 15 places, so a
  new version's first requests were refused and its release stopped
  (2026-12-18).
- **How many connections API v1 can hold.** Each worker process keeps up to 5
  connections while idle (`DATABASE_POOL_SIZE` in
  `policyengine_api/data/v2/database.py`), and can open 5 more while requests
  need them (`DATABASE_POOL_MAX_OVERFLOW`). With 2 processes in each instance:

  | Instances | Kept while idle | Most the pools allow |
  |---|---|---|
  | 8, the production limit | 80 | 160 |
  | 9: the first instance of a new version beside them | 90 | 180 |
  | 16: both versions at the limit, just after traffic moves | 160 | 320 |

  `--max-instances` applies to each version, so the last row is possible until
  the old version's instances stop. Full pools in 5 of those 16 instances would
  pass 200. That isn't expected, because an instance answers at most 6 requests
  at once: with one connection for each request, it holds at most 11, which is
  176 for 16 instances. Check these numbers against the limit of 200 before
  raising any of them.
- **Only 15 transactions of one role run at once** in transaction mode. The
  pooler makes the others wait, for up to 60 seconds by its default; this
  project's value wasn't read. API v1's limit of five seconds doesn't cover
  that wait, because it starts only once a transaction runs. The pooler then
  refuses the first statement, not the connection, and the request gets
  SQLAlchemy's `InternalError`. Keep transactions short.
- **Nothing may stay on a connection between transactions,** because the next
  one can run on another database connection. Use `SET LOCAL` and
  `pg_advisory_xact_lock`, not `SET` and `pg_advisory_lock`. psycopg's prepared
  statements are off (`prepare_threshold=None`) for the same reason.
- **Each statement may run for five seconds** (`DATABASE_TIMEOUT_SECONDS`). The
  pooler ignores a startup option in either mode, so API v1 sets
  `statement_timeout` at the start of each transaction. Without it, the
  database's own limit applies: two minutes, read on staging on 2026-12-18.
- **A connection refused because too many clients are connected is tried again
  for five seconds** (`policyengine_api.data.v2.connection_opening`). Two
  runtime events report it: see "Connections to API v2's database" in
  [`observability.md`](../engineering/skills/observability.md).

## Automated revision promotion and rollback

The push workflow serializes deployments and never promotes `LATEST` or a
mutable tag. For both staging and production it:

1. captures the stable URL and sole 100%-serving revision;
2. deploys a tagged revision with `--no-traffic`;
3. resolves the tag to an exact ready revision and immutable image digest;
4. tests the tagged URL;
5. re-resolves the tag and requires its exact revision and image digest to
   remain unchanged;
6. verifies that stable traffic still matches the captured revision;
7. assigns 100% to the exact tested revision with `--to-revisions`; and
8. health-checks the stable URL.

Promotion and stable verification are allowed to report failure long enough for
the workflow to run its rollback step. That step uses the same guarded command
with the revisions swapped, restores the captured revision, verifies both
control-plane traffic and stable health, and then leaves the deployment red.
This rollback only covers immediate deployment failures; later operational
rollback remains an explicit incident-response action.

## Simulation entrypoint deployment configuration

`SIM_ENTRYPOINT` is a GitHub Actions Environment variable configured separately
in the existing `staging` and `production` environments. Environment-bound
jobs expose it as the same-named environment variable. Deployment validation,
Cloud Run configuration, and the model-version compatibility check all require
only the URL selected by that value:

- `old_gateway_direct` requires `OLD_SIMULATION_GATEWAY_URL`;
- `cloud_run_simulation_entrypoint` requires
  `SIMULATION_ENTRYPOINT_URL`.

`OLD_SIMULATION_GATEWAY_URL` is a non-secret repository-level GitHub Actions
variable. `SIMULATION_ENTRYPOINT_URL` is a GitHub Actions Environment secret
configured separately in those same environments. Each environment-bound job
exposes both values under their same-named environment variables and passes
them to the deployed service as runtime configuration. If both URLs are
configured, both are retained on a revision, but an unselected future URL does
not block a direct-Modal deployment. The legacy `SIMULATION_API_URL` secret is
intentionally unsupported: its value is opaque, cannot be audited, and must
not silently choose a deployment upstream.

Each environment calls its own Simulation Entrypoint. The `staging` secret
holds the stable URL of the `policyengine-simulation-entry-staging` Cloud Run
service, which calls the staging Modal environment; the `production` secret
holds `https://simulation.api.policyengine.org`, served by
`policyengine-simulation-entry`. In each release, the staging and production
model-version alignment jobs first run
`.github/scripts/check_simulation_entrypoint_environment.sh`. It reads the
`x-policyengine-simulation-revision` header from the selected URL's `/health`
response and fails the release unless the revision belongs to that
environment's service, so a release whose `staging` secret points at
production, or the reverse, stops before it deploys. Staging's live simulation
tests therefore run against the staging simulation service and staging Modal
workers. The old gateway is one shared Modal app that reports no environment,
so `old_gateway_direct` is not checked.

## Auth0 tenants and tokens

Six Auth0 tenants issue the tokens API v1 accepts or requests. Each
environment signs users in through one tenant, gives PolicyEngine's servers
their tokens from another (decisions 1.1 · 5 and 6.1 · 1), and gives AI
assistants their tokens for API v2's MCP server from a third, the MCP tenant,
which signs people in through that environment's users' tenant. User sign-in
stays on `policyengine` and `policyengine-dev`; it doesn't move to API v1's own
tenants or to the MCP tenants, which hold no accounts of their own. The
settings named below hold the live values. This section records them as of
2026-11-18, and the two MCP tenants as planned on 2027-01-01, before they
were created, because the repository alone can't show which tenant issues
what.

| Tenant | Used by | What it issues | Issuer (`iss`) |
| --- | --- | --- | --- |
| `policyengine` | Production, and Simulation API tokens for both environments | Signed-in users' tokens for app v3; Management API tokens for API v1; Simulation API tokens; Household API tokens for partner clients and the developer portal, which API v1 doesn't accept | `https://auth.policyengine.org/` for user sign-in, `https://policyengine.uk.auth0.com/` for the rest |
| `policyengine-dev` | Staging, app v3 previews and local development | Signed-in users' tokens, the staging test user's tokens, and Management API tokens for API v1 | `https://policyengine-dev.uk.auth0.com/` |
| `policyengine-api` | Production | Client-credentials tokens for API v1's production server clients | `https://policyengine-api.uk.auth0.com/` |
| `policyengine-api-staging` | Staging | Client-credentials tokens for API v1's staging server clients | `https://policyengine-api-staging.uk.auth0.com/` |
| `policyengine-mcp` | Production | AI assistants' tokens of a signed-in person for API v2's MCP server at `https://api.policyengine.org/v2/mcp`; it signs people in through `policyengine` | Its own `*.auth0.com` domain, which `PUBLIC_API_MCP_AUTH_ISSUER` holds |
| `policyengine-mcp-dev` | Staging | AI assistants' tokens of a signed-in person for staging's MCP address; it signs people in through `policyengine-dev` | Its own `*.auth0.com` domain, which `PUBLIC_API_MCP_AUTH_ISSUER` holds |

A token's issuer is the address it was requested from, so `policyengine` has
two: its custom domain and its own `*.auth0.com` domain. Only `policyengine`
has a custom domain.

### Tokens in each environment

| Token | Requested by | Production tenant and audience | Staging tenant and audience | Settings |
| --- | --- | --- | --- | --- |
| Signed-in user, sent to API v1 | App v3; a PolicyEngine server may forward it in `PolicyEngine-User-Authorization` | `policyengine` through `auth.policyengine.org`, `https://api.policyengine.org/` | `policyengine-dev`, `https://staging-api.policyengine.org/` | `PUBLIC_API_AUTH_ISSUER`, `PUBLIC_API_AUTH_AUDIENCE` |
| Signed-in user, sent to API v2's MCP server | An AI assistant's MCP client, after the person signs in | `policyengine-mcp`, `https://api.policyengine.org/v2/mcp` | `policyengine-mcp-dev`, staging's MCP address | `PUBLIC_API_MCP_AUTH_ISSUER`, `PUBLIC_API_MCP_RESOURCE_URL`; accepted only at `/v2/mcp`, beside `/.well-known/oauth-protected-resource/v2/mcp` and `/.well-known/google-connected-apps`, which need no token |
| Server, sent to API v1 | PolicyEngine's servers | `policyengine-api`, `https://api.policyengine.org/` | `policyengine-api-staging`, `https://staging-api.policyengine.org/` | `PUBLIC_API_SERVER_AUTH_ISSUER`, `PUBLIC_API_AUTH_AUDIENCE`; the server's grant holds `internal_api:access` ([Giving a server access to API v1](#giving-a-server-access-to-api-v1)) |
| CI server, sent to API v1 | Deployed-API test jobs in `push.yml` | `policyengine-api`, `https://api.policyengine.org/` | `policyengine-api-staging`, `https://staging-api.policyengine.org/` | `CI_SERVER_AUTH0_*` |
| CI test user, sent to API v1 | Staging live tests, by the password-realm grant on the `policyengine-staging-ci` connection | None | `policyengine-dev`, `https://staging-api.policyengine.org/` | `STAGING_AUTH0_TEST_*` |
| Simulation API, sent by API v1 | API v1 | `policyengine`, `https://simulation-api.policyengine.org` | `policyengine`, `https://simulation-api.policyengine.org` | `GATEWAY_AUTH_*` |
| Management API, to delete Auth0 users (`delete:users`) | API v1 | `policyengine`, `https://policyengine.uk.auth0.com/api/v2/` | None | `AUTH0_MANAGEMENT_*` |
| Management API, to read users' profiles (`read:users`) | API v1 | `policyengine`, `https://policyengine.uk.auth0.com/api/v2/` | `policyengine-dev`, `https://policyengine-dev.uk.auth0.com/api/v2/` | `AUTH0_USER_PROFILES_*` |

### How API v1 tells the tenants apart

- API v1 verifies a bearer token with the signing keys, issuer and audience of
  the issuer the token names, and refuses any other issuer.
- From `PUBLIC_API_AUTH_ISSUER` it accepts signed-in users' tokens only. A
  client-credentials token from that issuer is refused, whatever permissions
  it holds.
- From `PUBLIC_API_SERVER_AUTH_ISSUER` it accepts only client-credentials
  tokens whose permissions hold `internal_api:access`, whatever their client.
  A client's token without it gets 401 "Authentication is required" on every
  route, `GET /health` included, and the INFO event
  `public_api_credential_refused` with `refusal_reason` `client_not_allowed`
  and `caller.client_id`.
- From `PUBLIC_API_MCP_AUTH_ISSUER` it accepts tokens at `/v2/mcp` only:
  a person's token whose audience is `PUBLIC_API_MCP_RESOURCE_URL` and whose
  `sub` starts with the prefix of the MCP tenant's sign-in connection,
  `oauth2|policyengine-users|`. The rest of `sub` is the person's `sub` in the
  users' tenant, so the MCP server acts for the account, keyed by
  `PUBLIC_API_AUTH_ISSUER` and that `sub`, that app v3 signs in to. Every
  other route refuses these tokens, because their issuer is neither
  `PUBLIC_API_AUTH_ISSUER` nor `PUBLIC_API_SERVER_AUTH_ISSUER`, and their
  audience isn't `PUBLIC_API_AUTH_AUDIENCE`.
- Deploy validation and the MCP server's startup require the three issuers
  to differ.
- Staging and production differ in both issuer and audience, so a token from
  one environment is refused in the other.
- `policyengine-api` and `policyengine-api-staging` refuse user access to their
  API definitions (`deny_all`) and have no sign-in connections.
- `policyengine` grants no client access to `https://api.policyengine.org/`, so
  it issues no client-credentials token for API v1.

Don't change `PUBLIC_API_AUTH_ISSUER` in an environment where users have signed
in: accounts are keyed by issuer and subject, so every user would get a new,
empty account (see "Settings" in
[`stage-12a-user-login.md`](stage-12a-user-login.md#settings)).

### Giving a server access to API v1

API v1 has no setting that names its servers. A server is let in when its
token holds the permission `internal_api:access`, which is defined on API v1's
API in both server tenants. Auth0 puts in a client-credentials token every
permission the client's grant for that API holds, in the token's `scope`,
unless the token request names fewer, so access is given and taken away in
Auth0 alone, one environment at a time:

1. In the environment's server tenant (`policyengine-api` for production,
   `policyengine-api-staging` for staging), create a machine-to-machine
   application for the server, or use its existing one.
2. Under that tenant's API for API v1 (the identifier
   `PUBLIC_API_AUTH_AUDIENCE` holds), authorize the application, which
   creates its grant, and give the grant `internal_api:access`. Give it
   `team_reports:write` too only if the server creates team reports.
3. Have the server request tokens with the client-credentials grant, its
   client ID and secret, and that audience. Send no `scope` parameter, or
   name `internal_api:access` in it: a request that names other scopes gets
   only those. A new token holds the permission; check its `scope` before
   the server's first request.

To take a server's access away, remove `internal_api:access` from its grant,
or delete the grant. A token already issued keeps working until it expires,
after the token lifetime set on that API in Auth0. In the same way, a token
issued before the grant got the permission lacks it, so the server must
request a new one.

### Where the settings come from

| Provider | Settings |
| --- | --- |
| GitHub `staging` and `production` environment variables | `PUBLIC_API_AUTH_*`, `PUBLIC_API_SERVER_AUTH_ISSUER`, `CI_SERVER_AUTH0_DOMAIN`, `CI_SERVER_AUTH0_CLIENT_ID`, `CI_SERVER_AUTH0_AUDIENCE`, `AUTH0_USER_PROFILES_DOMAIN`, `AUTH0_USER_PROFILES_CLIENT_ID` |
| GitHub `production` environment variables | `AUTH0_MANAGEMENT_DOMAIN`, `AUTH0_MANAGEMENT_CLIENT_ID` |
| GitHub `staging` environment variables | `STAGING_AUTH0_TEST_DOMAIN`, `STAGING_AUTH0_TEST_AUDIENCE`, `STAGING_AUTH0_TEST_REALM` |
| GitHub environment secrets | `CI_SERVER_AUTH0_CLIENT_SECRET`, and in `staging`, `STAGING_AUTH0_TEST_CLIENT_ID`, `STAGING_AUTH0_TEST_CLIENT_SECRET`, `STAGING_AUTH0_TEST_USERNAME`, `STAGING_AUTH0_TEST_PASSWORD` |
| GitHub environment secrets naming Secret Manager versions | `AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE`, `AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE` |
| GitHub organization secrets, shared by both environments | `GATEWAY_AUTH_ISSUER`, `GATEWAY_AUTH_AUDIENCE`, `GATEWAY_AUTH_CLIENT_ID`, and `GATEWAY_AUTH_CLIENT_SECRET_RESOURCE`, which names a Secret Manager version |

To compare this section with what is deployed:

```bash
# The GitHub settings of one environment
gh variable list --repo PolicyEngine/policyengine-api --env production

# The issuers and audiences on the service's latest revision
gcloud run services describe policyengine-api \
  --project policyengine-api --region us-central1 --format=json \
  | jq -r '.spec.template.spec.containers[0].env[]
      | select(.name | test("^(PUBLIC_API_(AUTH_ISSUER|AUTH_AUDIENCE|SERVER_AUTH_ISSUER)|GATEWAY_AUTH_(ISSUER|AUDIENCE))$"))
      | "\(.name)=\(.value)"'

# The issuer a tenant publishes
curl -s https://policyengine-api.uk.auth0.com/.well-known/openid-configuration \
  | jq -r .issuer
```

## IAM and bootstrap constraints

- The GitHub deploy service account holds `roles/run.developer`: it can deploy to
  existing services but cannot create the `allUsers` → `roles/run.invoker` binding a new
  service needs. The production and staging services received this binding during their
  one-time setup. Routine deployments pass no public-access option, preserve the existing
  service access policy, and require no IAM policy update permission.
- `deploy_cloud_run_candidate.sh` always deploys `--no-traffic`, which gcloud rejects on
  service creation. **A project owner therefore sets up each new Cloud Run service
  manually** with a placeholder image, runtime service account, and public access. The
  owner can configure public invocation separately after service creation:

  ```bash
  gcloud run services add-iam-policy-binding "$SERVICE_NAME" \
    --project policyengine-api \
    --region us-central1 \
    --member allUsers \
    --role roles/run.invoker
  ```

  The first automated deployment replaces the placeholder revision entirely. See
  `history/pr4-stage1-staging-service-runbook.md` for the complete setup pattern.
- Both services currently run as the dedicated runtime service account and share the
  prod-named Secret Manager secrets and the production Cloud SQL instance. Known
  follow-up: per-service secrets became possible once the services split; migrate in a
  later stage.

## Verification commands

```bash
# Service state, runtime SA, traffic tags
gcloud run services describe policyengine-api \
  --project policyengine-api --region us-central1 \
  --format 'value(status.url, spec.template.spec.serviceAccountName, status.traffic)'

# IAM (expect allUsers -> roles/run.invoker)
gcloud run services get-iam-policy policyengine-api-staging \
  --project policyengine-api --region us-central1

# Readiness
curl -s -o /dev/null -w '%{http_code}\n' "$SERVICE_URL/health"
```

## Rewriting stored policies

`scripts/rewrite_stored_policies.py` changes policies stored in API v1's and
API v2's databases, from a person's machine and as the deployed service's own
users. No deployment or workflow runs it. Its steps, access and undo are in
[`stored-policy-rewrite.md`](stored-policy-rewrite.md).

## Public load-balancer routing

`lb-api` must use `bs-cloud-run` as its single default backend. It must not
contain a weighted default action or reference a retired backend. Inspect the
complete URL map before and after any intended routing change because
`url-maps import` replaces the entire resource:

```bash
gcloud compute url-maps describe lb-api --project policyengine-api \
  --format='yaml(defaultService,defaultRouteAction,pathMatchers)'
curl -s -o /dev/null -w '%{http_code}\n' \
  https://api.policyengine.org/health
```

Application rollback restores the previously serving Cloud Run revision. It
does not change DNS or the load-balancer backend.

## History index

- `history/migration-pr1-baseline-runbook.md` — PR 1 baseline capture
- `history/migration-pr2-fastapi-shell-runbook.md` — PR 2 FastAPI/ASGI shell
- `history/migration-pr3-cloud-run-candidate-runbook.md` — PR 3 candidate/promote
  pipeline (documents the pre-Stage-1 single-service behavior)
- `history/pr4-stage1-staging-service-runbook.md` — PR 4 Stage 1 staging service split,
  startup stabilization, and acceptance checks
