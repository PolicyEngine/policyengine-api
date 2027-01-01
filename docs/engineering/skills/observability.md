# Observability engineering rules

Read this file before changing request correlation, calculation correlation,
logging, traces, metrics, simulation requests, or runtime stage names.

## Identifier registry

Use each identifier for its defined scope:

| Identifier | Scope | Created by | Durable |
| --- | --- | --- | --- |
| `request_id` | One HTTP request | HTTP request instrumentation | No |
| `observability_id` | One complete household calculation or society report | The first service that accepts the calculation | Yes for asynchronous reports |
| `submission_claim_id` | One attempt to acquire ownership of a simulation submission | API v1 economy service | Only as submission metadata |
| `job_id` | One annual simulation job | Simulation API | Yes, as functional job state |
| `batch_job_id` | One budget window simulation job | Simulation API | Yes, as functional batch state |
| `evaluation_id` | One run of an API v2 report, or of a simulation calculated on its own: that run's ID | Simulation API | Yes, as the run's ID |
| `simulation_execution_id` | One run of an API v2 simulation: that run's ID | Simulation API | Yes, as the run's ID |

`observability_id` is a canonical UUID string used only to query diagnostic
records. Do not use it for idempotency, cache ownership, authorization,
database identity, routing, or calculation behavior. Do not create one for
health checks, metadata reads, invalid requests, missing reports, or ordinary
status requests.

## HTTP lifecycle

Transport `observability_id` only in
`X-PolicyEngine-Observability-Id`. HTTP middleware validates an incoming value
and stores it as a candidate. Middleware must not bind it or generate a new
value for every request.

A calculation boundary calls `start_observability_id`. This uses an already
bound value, then a valid incoming candidate, and otherwise creates a UUID. It
binds the selected value to the request and observability runtime. Household
calculation routes call it only after request validation. On a cache miss, the
route constructs and validates the PolicyEngine situation, binds the identifier
before the successful normalization span ends, and reuses that prepared
simulation for the calculation. Pre-acceptance validation must not emit a run
stage span that cannot carry the selected identifier. A successful cache hit
binds the identifier after the cache returns. A request that fails situation
parsing must never call `start_observability_id`.

For a new economy report, acquire submission ownership before calling
`start_observability_id`. Persist the selected identifier in the report state
written after submission. A request that reads existing report state calls
`restore_observability_id`; a persisted value is authoritative even when the
polling request supplies a different header. Older records with a null value
remain null. Never create a replacement identifier while polling.

The HTTP response contains the header only when the request started a
calculation, continued one synchronously, or restored an existing report
identifier.

## Request caller

Every served request's record says who sent it. Before route matching, the
ASGI shell checks the `Authorization` header (`policyengine_api.request_caller`)
and adds to the request's runtime record, for Flask and native routes alike:

- `caller.kind`: `none` (no credential), `server` (an Auth0
  client-credentials token from API v1's own tenant whose permissions hold
  `internal_api:access`) or `user` (a signed-in user's valid token);
- `caller.client_id`: the server's Auth0 client ID, only for `server`;
- `caller.dashboard`: the dashboard whose page a server's request is for, such
  as `keep-your-pay-act`, only for `server`. The website sends it in
  `PolicyEngine-Dashboard`, from its own list of dashboards. API v1 records it
  only when it is lowercase letters, digits and single hyphens, at most 63
  characters. It is telemetry: never route, authorize or rate-limit by it.

A user's subject or email address is never recorded. While enforcement is
off, a request without a credential records nothing of its own. A refused
credential is a runtime event at INFO, `public_api_credential_refused`, with
`refusal_reason`, the method, the path, `request.id` (the response's
`X-PolicyEngine-Request-Id`) and, for a validly signed client token without
`internal_api:access` (`refusal_reason=client_not_allowed`) or from the
users' tenant, `caller.client_id`. API v2's MCP server at `/v2/mcp` records
its own refusals as the same event, with `url.path` `/v2/mcp`; a validly
signed MCP tenant token refused because its `sub` names no account adds
`mcp.refusal_detail=subject`, and no other refusal carries that attribute.
With
`PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=1`, a request
refused for having no server credential is the same event, with
`refusal_reason=credential_required` and its `caller.kind`. A refused request
to a Flask route never reaches Flask, so that event is its only record. A
bearer token that cannot be checked, or an unreadable enforcement setting, is
a WARNING event, `public_api_credential_check_unavailable`, with
`error_type`, the method, the path and `request.id`. A refused request's
runtime records carry no `caller.*` attributes; its event says why it was
refused.

These are runtime events (`ObservabilityRuntime.event`), not
standard-library log records. The deployed process leaves the root logger at
Python's default WARNING, so an INFO record from a module logger without its
own level is dropped before the runtime's handler sees it. Attribute names
must avoid the runtime's prohibited key parts (such as `authorization`,
`credential` and `token`), which it drops.

## v2 metadata read failures

A v2 metadata read that answers the generic 503 "V2 metadata catalog is
unavailable", or the 500 "V2 metadata query failed", records one runtime
event at ERROR, `v2_metadata_read_failed`
(`policyengine_api.fastapi_routes.v2.metadata.read_failure_support`). The
runtime adds the request's ID, method and matched route. The event adds
`http.response.status_code`, `error_type` (the caught error's class as
`module.QualifiedName`), `failure_category` (`v2_metadata_catalog_unavailable`
or `v2_metadata_query_failed`), `error.cause_types` (the classes of its
`__cause__` chain, outermost first), `database.sqlstate` (the first SQLSTATE in
the chain) and `database.connection_invalidated` (SQLAlchemy's lost-connection
flag). The scheduled error-issue job groups the event by route, `error_type`
and `failure_category`. A pruned catalog version, or a missing parameter tree
or search file, answers with its own message and records nothing. On the two
routes that share one read of a whole catalog version
(`response_cache_support`), only the request that ran the failed read records
it; requests that waited for it answer with a copy of its 503. The event never
carries an error's message: SQLAlchemy's and the driver's name the SQL
statement and its parameters, and can name hosts, addresses and credentials.

## Connections to API v2's database

A connection to API v2's database that is refused because too many clients are
connected is tried again for up to five seconds; any other failure is raised at
once (`policyengine_api.data.v2.connection_opening`). Two runtime events report
it:

- `v2_database_connection_retried`, at WARNING: a later try succeeded, so the
  code that asked for the connection only waited;
- `v2_database_connection_failed`, at ERROR: no try succeeded, and that code got
  the error. A `/v2/` route then answers with an error. Copying an API v1 write
  into API v2, and the check of the countries list at startup, log the failure
  and go on.

Neither is recorded when a statement of API v1's fails on an open connection, or
when every connection of the process's own pool stayed in use for five seconds.
SQLAlchemy's own statements before it hands out a connection, its liveness check
and the initialization on a process's first one, count as opening it.

Both carry `database.connection_failure`, the reason of the last failure;
`database.connection_attempts`; and `failure_category`, the reason again, which
the scheduled error-issue job groups events by. The reason is one of
`client_limit_reached`, `credentials_refused`, `host_not_found`, `timed_out`,
`refused_by_host`, `tls_failed` and `unrecognised`, from fixed phrases in the
driver's message. The events never carry the message itself, which can name
hosts, addresses, roles and credentials. For `client_limit_reached`, see
"Connections to API v2's database" in
[`cloud-run-operations.md`](../../migration/cloud-run-operations.md).

## Simulation client transport

The simulation HTTP client reads identifiers from request context. Its request
hook sends `request_id` and any bound `observability_id` in their respective
headers. API v1 never replaces its selected identifier with a value from an
HTTP response.

Do not add `observability_id` to a simulation JSON body, `_telemetry`, or
execution result data class. The simulation API carries it through HTTP headers,
persists it beside functional job state, and transports captured trace context
to Modal as a separate function argument.

The client's transport (`policyengine_api/libs/simulation_entrypoint_transport.py`)
sends a GET once more, on a new connection, after `httpx.ReadError`,
`httpx.WriteError` or `httpx.RemoteProtocolError`. It never retries a POST,
which may already have submitted a job, a timeout or an HTTP error status. The
retry's connect, read, write and pool timeouts are each at most 10 seconds
(`RETRY_TIMEOUT_SECONDS`), or the request's own if lower, and a retry that
times out is not retried again.

A GET that gets no response, after that retry where it applies, raises
`SimulationEntrypointConnectionError`, which the economy routes answer with
502. There are two exceptions:

- For a finished stored impact, the annual economy route asks which worker app
  the request resolves to, to check whether the impact is out of date
  (`_should_refresh_cached_impact` in `services/economy_stored_impacts.py`).
  If that request gets no response, the route answers from the stored impact
  as it is.
- `health_check` (`GET /health` on the simulation service) returns False, and
  `/simulation-gateway-check` answers 503.

Because the client is given its transport, httpx doesn't read the
`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` or `NO_PROXY` environment variables
for it: httpx builds proxy transports from them only when it builds its own
transport. None of them is set where the API runs. Setting one has no effect
on this client.

Each request the client sends, a retry included, is one
`simulation_entrypoint.request` event through the observability runtime
(`policyengine_api/libs/simulation_request_diagnostics.py`):

- `connection.new` says whether the attempt tried to open a new connection. It
  is true for a connection that was refused, which has no file descriptor.
- A connection that opened records its age, file descriptor, local port and
  request number. A reused one also records its idle time, which runs from
  the end of the last response read on it (httpcore's
  `http11.receive_response_body.complete` trace event, before the connection
  goes back to the pool).
- httpcore's trace events give when each step happened (`timing.<step>_ms`).
- A failed attempt records the type, errno and errno name of the `OSError` in
  the exception chain, the time from sending the request to the failure, and
  whether a retry follows. It never records the error's message, which can
  quote a response header.
- When a read, a write or a TLS handshake on the connection fails, or a read
  returns no data, the attempt also records the socket's file descriptor,
  local port and readiness at that moment (`failure.socket_*`).
  `failure.socket_eof` means the read returned no data: the server closed or
  reset the connection. Over TLS the two can't be told apart, because Python's
  `ssl` module turns a reset into the end of the stream. It never reads the socket's pending error
  (`SO_ERROR`): reading it clears it, and on a reassigned file descriptor it
  would clear another socket's error. A failed TLS handshake closes the
  socket, so the connection's file descriptor and local port from when it
  connected are recorded instead.

The v1 Cloud SQL pool (`policyengine_api/data/orm_pool_events.py`) records
the following events. Every one carries `database_pool.engine`
(`v1_cloud_sql`), and none carries an error message.

- `database_pool.connect`, `database_pool.close` and
  `database_pool.close_detached`, with `database_connection.fd` and
  `database_connection.local_port`. The connect listener saves them in the
  pool entry's `info`, because pymysql drops its socket before it raises the
  error that invalidates a connection, and the other listeners read them back.
- `database_pool.invalidate` and `database_pool.soft_invalidate`, with the
  saved fd and local port and `database_failure.error_type`,
  `database_failure.driver_error_code`, `database_failure.os_error_type`,
  `database_failure.os_errno`, `database_failure.os_errno_name` and
  `database_failure.os_error_reason`.
- `database_pool.error` for each database error, with
  `database_error.is_pre_ping`, `database_error.is_disconnect`,
  `database_error.error_type`, `database_error.driver_error_code`,
  `database_error.os_error_type`, `database_error.os_errno`,
  `database_error.os_errno_name` and `database_error.os_error_reason`. A
  failed ping invalidates the connection with a bare `InvalidatePoolError`, so
  only this record has the ping's cause.

An `os_error_reason` field is an `ssl.SSLError`'s OpenSSL reason, given in
place of an errno name.

The pool also sends the Cloud SQL connector's lazy refresh module's fixed
messages to the logs, as fixed text, at INFO or the record's higher level:

- a certificate refresh starting, completing or failing. A failed refresh's
  message ends with the exception's text, which is left out; if the record
  carries the exception, its type is recorded instead (`error_type`);
- the new certificate's expiry (`certificate_expiration`);
- for each new database connection, that the cached certificate is still valid.

Other messages from that logger are dropped.

A file descriptor number is free for reuse as soon as its socket closes. A
database connection that opens with the number of an HTTP connection that is
still open, with no close recorded for that number in between, would show that
the HTTP connection's socket was closed underneath it. A failed attempt whose
`failure.socket_local_port` differs from its `connection.local_port` had its
file descriptor reassigned to another socket.

## Runtime stages

All API v1 span names for supported calculation configurations are defined in
`policyengine_api.observability.stages`. Runtime code imports the applicable
`StagePlan` and calls `plan.name(Stage.VALUE)`. Do not add span name string
literals in route or service code.

When adding a calculation configuration or stage:

1. Add it to `RunConfiguration` or `Stage`.
2. Add it to the applicable plan in `RUN_STAGE_REGISTRY`.
3. Import that plan in runtime code.
4. Add focused tests for the stage and identifier lifecycle.

## Metric resource identity

`service.instance.id` identifies one telemetry-producing process. Cloud Run
revision names identify deployed code and are shared by multiple containers and
Gunicorn workers, so they must not be used alone as the instance identifier.
Construct the value with `policyengine_observability.process_instance_id` after
the worker process starts.

The central collector adds the configured Google Monitoring `location` only to
metrics. Logs and traces retain the workload's actual `cloud.region`. Deploy
collector configuration changes with the `Deploy observability collector`
workflow; committing `gcp/observability/collector/config.yaml` alone does not
change the live Cloud Run service.

## Worker exits

gunicorn's master writes an ERROR record when a signal ends a worker
unexpectedly (`policyengine_api/gunicorn_worker_exits.py`, loaded through the
settings module `policyengine_api.gunicorn_config` that `gcp/cloud_run/start.sh`
names). The message is `Signal <name> ended gunicorn worker process <pid>`,
with the attributes `signal`, `signal_number` and `worker_pid`, in the
operation `gunicorn.worker_exit`, which also writes an INFO
`operation.completed` record. The daily report groups these records by their
first three words, so each signal gets a group of its own, and names the
operation in the issue's title.

- A worker that exits with an exit code writes no record, nor does one that
  SIGTERM or SIGQUIT ends (gunicorn's stop signals; Cloud Run's SIGTERM
  reaches workers through the master) or SIGINT ends (a shell's Ctrl-C reaches
  every process in the group), nor one that SIGKILL ends after
  the master sent it SIGKILL itself, as it does to workers still running when
  its graceful timeout ends at shutdown. A worker the master killed after its
  timeout (`worker.aborted`) is recorded.
- The master never imports `policyengine_api.observability`, whose import
  builds the API's runtime: a worker forked afterwards would reuse it. So the
  operation name is not in the stage registry. The master takes the service
  and deployment identity from `policyengine_api.observability_identity`,
  which the API's runtime uses too, and writes each record through a runtime
  of its own with OpenTelemetry off and inline standard-output logging, which
  starts no thread.
- gunicorn's `child_exit` hook gets no wait status, so the `on_starting` hook
  wraps `os.waitpid` in the master to keep the status of each child it reaps,
  and wraps the master's `kill_worker` to note the workers it sends SIGKILL.
- The hooks never raise: an exception in a hook stops gunicorn's main loop and
  every worker. A failure goes to gunicorn's error log instead.

## Trace boundaries

HTTP instrumentation carries W3C trace context across synchronous calls. The
simulation API carries that trace context through asynchronous Modal dispatch.
The submission and worker work can therefore form one distributed trace.
Native ASGI instrumentation must start request spans with the matched route
template. Never use the unresolved request path as a span name.

A later polling request starts a new trace. Its logs and spans share the
persisted `observability_id` with the submission trace. Measure a complete
report by querying all diagnostic records with that identifier, then use the
registered stage names to break down elapsed time.

When an economy report selects or restores its identifier inside a nested
stage, reapply the identifier after that stage exits so each containing economy
span receives it. HTTP completion handling must reapply a bound identifier
before ending the server request span. Keep these calls behind local exception
boundaries so a runtime failure cannot change the response.

API v2's worker calls use the same `observability_id` as the report that
started them.

## Failure behavior

Invalid observability configuration must fail during build or deployment
validation. After a service starts serving application traffic, logging,
tracing, metrics, context binding, and export failures must not alter an
application result or HTTP status.

Normalize all identifiers received from callers or downstream services. Keep a
local exception boundary around runtime context binding because observability
package failures must not escape into request processing.

Focused tests must cover:

- identifier creation at calculation submission boundaries;
- HTTP propagation to the simulation API;
- persistence and restoration during polling;
- persisted values taking precedence over polling headers;
- older records with null identifiers;
- observability failures leaving application results unchanged.
