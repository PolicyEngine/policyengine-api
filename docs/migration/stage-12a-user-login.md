# Stage 12A: user accounts and v1-anchored user associations

Stage 12A saves app v3 users' work in the Public API database, whether or not
they are signed in. A signed-in user authenticates with Auth0 social sign-on;
a signed-out browser identifies itself with a random UUID it keeps. The
Public API turns either credential into a PolicyEngine user ID and writes that
ID onto every saved policy, household, simulation, and report. Saved records
point at the v1 artifacts the app already creates. At sign-in, the browser's
signed-out work moves into the signed-in account.

## Consumers

Only app v3 (the flagship shell in `policyengine-app-v2`) consumes these
routes. The legacy builder stays browser-only, signed in or not.

- **Signed out.** App v3 generates a random UUID once per browser
  (`crypto.randomUUID()`), keeps it, and sends it as
  `PolicyEngine-Unauthenticated-User: <uuid>` on every `/v2/me*` and
  `/v2/user-*` request made while signed out. Its saved reforms and reports
  are stored server-side under that browser's unauthenticated user.
- **Sign-in.** Right after sign-in, app v3 calls
  `POST /v2/me/upgrade?country_id=` with both the bearer token and the
  browser's header. The browser's signed-out work then belongs to the account
  (see "Conversion and merge"). Afterwards app v3 sends only the bearer token.
- **Account.** App v3 calls `GET /v2/me` on its account page.
- **Saved work.** App v3 reads and writes `/v2/user-policies` (its reforms),
  `/v2/user-reports` and `/v2/user-households`. `/v2/user-simulations` has no
  app consumer yet.
- **Shared reports.** An app v3 report link carries the report's
  user-report ID. Whoever opens it, signed in, signed out, or another user,
  reads `GET /v2/shared-reports/{id}?country_id=` with no credential (see
  "Shared reports").

## User types and credentials

`users.user_type` is `unauthenticated`, `standard`, `author` or `admin`, in
that order: each type has every permission of the types before it, and
`user_type_meets_minimum` in `policyengine_api/services/v2/identity/validators.py`
checks a type against a minimum.

- A **signed-in** user, of type `standard`, `author` or `admin`, is backed by
  one or more verified sign-in identities. Every user that existed before the
  Stage 12A revision (`fbb7488ebe8a`), including the Stage 10 legacy-mapping
  users, is standard, and so is every user a first sign-in provisions.
  Signing in again, and moving a browser's records into the account at
  sign-in, never changes a stored type: every request resolves a signed-in
  user with the type stored in `users`.
- An **unauthenticated** user belongs to one signed-out browser. Its `id` is
  the browser's UUID, and every other user column (`first_name`, `last_name`,
  `email`, `primary_country`) is NULL. Its timestamps work as usual.

The router-level authenticator (`NativeRouteDependencies.require_user`) turns
a request into a principal before query, path, and body validation (only a
body that is not parseable JSON is rejected, with 422, by FastAPI first):

| Request | Principal or response |
| --- | --- |
| `Authorization: Bearer <token>`, not a server's | Validated as below; a valid user token is a `UserPrincipal`. The unauthenticated-user header is ignored. |
| A server's token in `Authorization` | The user the server forwards: `PolicyEngine-User-Authorization: Bearer <token>` takes the place of `Authorization` in this table, and `PolicyEngine-Unauthenticated-User` works as below (see [Settings](#settings)). |
| No bearer token, `PolicyEngine-Unauthenticated-User: <canonical UUID>` | `UnauthenticatedPrincipal(user_id)`. Needs no Auth0 configuration. |
| No bearer token and no header, or a header that is not a canonical UUID | 401 with `WWW-Authenticate: Bearer` |

A canonical UUID is the lowercase, hyphenated form that
`crypto.randomUUID()` produces (`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`).
Uppercase, unhyphenated, braced, and `urn:uuid:` forms are rejected.

Bearer tokens are RS256 Auth0 access tokens for the Public API audience.
`libs/user_auth.py` validates them against `{issuer}.well-known/jwks.json` and
checks `iss` and `aud`. The decoder is ported from the Simulation Entrypoint.
For a bearer token in `Authorization`, the credential check before routing
answers first (see [Settings](#settings)):

- an invalid token, or another scheme: 401 with `WWW-Authenticate: Bearer`
  and "Authentication is required" (an invalid token never falls back to the
  header);
- a machine-to-machine (`…@clients`) token from the users' tenant, or from
  API v1's own tenant (`PUBLIC_API_SERVER_AUTH_ISSUER`) but without
  `internal_api:access` in its permissions: the same 401, as is any token
  from API v1's own tenant without a client subject;
- a client's token from API v1's own tenant whose permissions hold
  `internal_api:access`, whatever the client: the request is from a server,
  so the user routes read the user it forwards (below), and answer 401 when
  it forwards none;
- authentication not configured, or signing keys unreachable: 503.

The user routes' own `WWW-Authenticate: Bearer error="invalid_token"`
answer remains for a token that passes the check and then fails the routes'
second validation, for example by expiring in between.

The type alias `AccountPrincipal = UserPrincipal | UnauthenticatedPrincipal`
flows from the routes through every service.

An unauthenticated principal never acts on a signed-in user. When its UUID
names a signed-in user (one converted from this browser, or anyone else's), the
request gets 401 with `WWW-Authenticate: Bearer` and the message "This
browser's saved work now belongs to a signed-in account; sign in to continue".
After a conversion, app v3 should sign the user in, or generate a new UUID to
start a new signed-out session.

CORS already allows every request header (`allow_headers=["*"]` in
`asgi_factory`), so browsers may send `PolicyEngine-Unauthenticated-User`
cross-origin; a unit test covers the preflight. OpenAPI publishes the header as
the `UnauthenticatedUser` API-key security scheme, an alternative to
`UserAccessToken`.

## Minimum user types and admins

A route can require a minimum user type with a dependency from
`policyengine_api/fastapi_routes/v2/user_type_support.py`
(`minimum_user_type_dependency`). It reads the caller's stored type without
provisioning a user: a signed-in caller with no user yet counts as standard,
and a signed-out browser as unauthenticated. Below the minimum the route
answers 403; when the type can't be read, 503.

Only admins use the routes under `/v2/admin`. The router checks the caller's
type first, and each operation checks it again in its own transaction.

| Route | What it does |
| --- | --- |
| `GET /v2/admin/users?email=&offset=&limit=` | Signed-in users, newest first; `email` matches any part of the user's own or any identity's stored email, or, with Auth0 user profiles configured, of the user's Auth0 email (see "Emails and names from Auth0"), ignoring case, with every character, `%` and `_` included, matching itself. |
| `GET /v2/admin/users/{user_id}` | One signed-in user. |
| `PATCH /v2/admin/users/{user_id}` `{"user_type": …, "expected_user_type": …}`, each `standard`, `author` or `admin` | Changes the type and records the change. The type the user already has changes and records nothing, whatever `expected_user_type` is. Otherwise `expected_user_type`, the type the admin last read, must still be the stored type: when it differs, the change is refused with 409 and nothing is written. Only the type is compared, so a type changed and changed back since the read is not detected. |
| `GET /v2/admin/users/{user_id}/user-type-changes` | The user's recorded changes, newest first. |
| `GET /v2/admin/users/{user_id}/saved-items` | Read-only: what the user's own `GET /v2/me/export` returns, the user and every policy, dynamic, household, simulation and report it saved, in every country. The user's `email` is the one its admin user item shows; its names are the stored ones, as the user's own export has them. |
| `DELETE /v2/admin/users/{user_id}` | Deletes the user's account and saved records, and the Auth0 users of its sign-in identities, as `DELETE /v2/me` deletes the caller's own (see [Admins' account deletions](#admins-account-deletions)). 204. |

An admin user item is `{id, user_type, email, first_name, last_name,
primary_country, created_at, last_seen_at}`. Without Auth0 user profiles,
`email` is that of the most recently seen of the user's identities that has
one, else the user's own, and the names are the user's stored ones;
`last_seen_at` is when the user's most recently seen identity was last seen. Unauthenticated users are
never listed, read, changed or deleted (404), since their IDs are their
browsers' credentials.

An admin's read of saved items and the user's own export run the same code,
`export_user_in_session` in `services/v2/user_accounts/services.py`, which
reads the user and its saved items by user ID. Each successful read is
recorded as the runtime event `admin_read_v2_user_saved_items`, with
`admin_v2_user_id` and `v2_user_id` (both signed-in users' IDs) and nothing
the user saved. A refused read (403 or 404) emits no event, so the event
never names an unauthenticated user's ID; the request log and Cloud Run's own
request logs still record every request's path, which holds the requested ID,
as they do for the other admin routes. It is a runtime event
(`ObservabilityRuntime.event`) rather than a log record because the deployed
process leaves the root logger at WARNING, which drops a module logger's INFO
records (see `docs/engineering/skills/observability.md`).

### Emails and names from Auth0

Auth0 access tokens carry no email claim, and the Public API stores no email
it doesn't receive, so stored emails are mostly empty. With the
`AUTH0_USER_PROFILES_*` settings (see "Settings"), the admin routes read each
user's email and names from the users' Auth0 tenant through its Management
API when an admin asks, and store none of them:

- Only identities whose issuer equals `PUBLIC_API_AUTH_ISSUER`, normalized
  with a trailing `/` as identities store it, are looked up; their subjects
  are Auth0 user IDs. Identities from any other issuer keep their stored
  values. The profile settings are refused without `PUBLIC_API_AUTH_ISSUER`
  (readiness and the deploy validation fail), since no identity could be
  looked up.
- `GET /v2/admin/users` reads the page from the database as before, then
  reads the page's profiles with one `GET /api/v2/users` search for each
  group of at most 50 user IDs (`q=user_id:("…" OR "…")`,
  `search_engine=v3`, `sort=user_id:1`, only `user_id`, `email`,
  `email_verified`, `given_name`, `family_name` and `name`), all through one
  HTTP client, so one connection serves them. `GET /v2/admin/users/{user_id}`,
  the `PATCH` response, the history's `changed_by_email` and the saved-items
  read's user `email` are filled the same way.
- Each user's profiles are taken in identity order, most recently seen
  first. `email` is the first verified email, else the first email, else the
  stored one. `first_name` and `last_name` are the given and family names of
  the first profile with either, each else the stored one; when neither a
  profile nor the user has a first or last name, a profile's full `name` that
  isn't an email address (Auth0 sets a password user's `name` to its email)
  is the first name.
- `GET /v2/admin/users?email=…` refuses text with `<` or `>` with 422
  before any Auth0 call, with or without the profile settings: no email
  address holds them unquoted, and Auth0's query syntax reads them as a
  range (`email:>a*`) and can't escape them. It then searches Auth0 for the
  users whose email contains the text: `email:*text*`, or `email:text*` (a
  prefix) for fewer than three characters, since Auth0 needs three
  characters after a leading wildcard. The text is lowercased, and every
  Lucene special character (`+ - & | ! ( ) { } [ ] ^ " ~ * ? : \ /`) and
  whitespace in it is escaped, so it can't change the query. Results are
  read 50 a page, sorted by user ID so pages don't shift, through one HTTP
  client, counting each user once. The search stops once more than 200
  Auth0 users match (`MAXIMUM_EMAIL_SEARCH_MATCHES`), which takes at most
  five pages, and the route answers 422 "More than 200 users match that
  email text; enter more of it"; exactly 200 are served. A full fifth page
  counts as more than 200 too: only duplicate or ID-less entries can make
  it full, and it may hide more users. Otherwise the
  route lists the users with an identity from the users' issuer among
  those Auth0 users, together with the users whose stored email matches as
  before, newest first, with the same `offset`, `limit` and `has_more`.
  Auth0's search is eventually consistent, so a user created or changed
  moments ago may be missing. Without the profile settings (local
  development), the search reads stored emails only.
- When the profile settings are present but Auth0 can't answer (a timeout,
  a connection error, a failed token request, 403 for a client without
  `read:users`, 429, a 5xx), the list, the single read, the `PATCH`
  response, the history and the saved-items read answer with stored values
  and record the WARNING
  `admin_user_profiles_unavailable` with only the operation, the error type
  and a cause: `http_<status>` (`http_403` for a client without
  `read:users`, `http_429` for rate limiting), `timeout`,
  `connection_error`, `unreadable_answer`, `token_http_<status>`,
  `token_unreadable_answer`, `secret_unavailable`, `invalid_settings` or
  `unknown`; never an email, a user ID, a token or a secret. A type change
  is committed before its response reads Auth0, so it stands either way. An
  email search can't be served without Auth0 and answers 503.
- Each Auth0 call is a Management API request, rate limited per tenant (2 a
  second on the Free plan). A rate-limited request (429) is retried once
  after the wait Auth0 gives, from `Retry-After` (which comes first) or
  `X-RateLimit-Reset` less the current time, when that wait fits in what is
  left of the admin request's budget: 2 seconds of waiting in total, shared
  by the email search and the profile read of one admin request
  (`policyengine_api.libs.rate_limit_wait_budget`; a negative or non-finite
  wait is never taken). Otherwise,
  or when the retry is rate limited too, or the wait isn't a finite number,
  Auth0 counts as unable to answer. A page of 100 users needs at least two
  profile searches, and an email search at most five pages more.

The response shapes are unchanged; the routes' OpenAPI descriptions say where
the emails and names come from.

Each change is a row of `user_type_changes`: the user, the previous and new
types, the admin (`changed_by_user_id`), the `source`, `admin_route`,
`invitation` or `script`, and `dismissed_at`, when the user dismissed the
app's notice of it. Deleting the user deletes its changes; deleting the admin
keeps them with no admin.

A change that would leave no admin is refused with 409, and so is the last
admin's `DELETE /v2/me` and the last admin's deletion of their own account
through `DELETE /v2/admin/users/{user_id}`. Every change, the script's and an
invitation's included, every invitation an admin creates, resends or revokes,
and every signed-in account deletion, an admin's included, first takes one
transaction-scoped advisory lock
(`pg_advisory_xact_lock(8629020026100001)`), then reads the admins in a
statement of its own and checks the caller, the invitation's admin and the
deleted user against them. Because of that lock, concurrent changes,
invitations and deletions run one at a time, and each reads the admins the
ones before it committed; an admin demoted or deleted by an earlier change or
deletion is then refused with 403. An admin's change to
another type then also compares the user's locked row with
`expected_user_type`, as the route table says; the script's changes don't. Locking the admins' rows instead would miss
a user promoted while the lock was awaited, since a waiting query rechecks
only the rows its snapshot matched.

### Admins' account deletions

`DELETE /v2/admin/users/{user_id}` deletes another signed-in user's account
the way `DELETE /v2/me` deletes the caller's own, through the same code
(`V2AccountService.delete_user_account_as_admin`, which shares the deletion
by user ID with `delete_account`):

1. When Auth0 Management is configured, it reads the client secret and
   obtains a Management token first; if either fails it answers 503 with
   nothing deleted.
2. In one transaction it takes the user-type change lock, reads the admins,
   and refuses a caller who isn't one of them (403), an ID with no signed-in
   user, including an unauthenticated user's (404), and the only admin (409).
   It then deletes the user's `legacy_user_mappings` rows and the user, whose
   identities, saved records and type changes cascade.
3. It deletes the Auth0 user of each of the user's sign-in identities from the
   Public API's issuer, oldest first, trying every one even after one fails,
   since the identities that named them are already gone. If any fails it
   answers 502. Unlike `DELETE /v2/me`, a retry finds no user and answers
   404, so the message says how many of the Auth0 users of the account's
   identities from the Public API's Auth0 tenant remain, and tells the admin
   to find them in Auth0 by the email the admin user routes showed for the
   user before the deletion, and delete them there. The response names no
   email, subject or token, and the user's row, with its email, is gone.
   Without
   Auth0 Management the Auth0 users are kept, as for `DELETE /v2/me`, and so
   they are when none of the user's identities is from the Public API's
   issuer; each case logs a WARNING record
   (`auth0_user_deletion_skipped_not_configured`,
   `auth0_user_deletion_skipped_no_identity_under_issuer`).

Since the caller must be an admin, the deleted user can be the only admin only
when admins delete their own account. That is allowed while another admin
exists: the account is deleted exactly as by `DELETE /v2/me`, its Auth0 users
included, and the admin's next request has no user, so the admin routes
answer 403. The only admin's own deletion is refused with 409 and deletes
nothing. Two admins deleting each other at once leave one: the second deletion
to get the lock finds its caller deleted and is refused with 403.

Deleting an account, by `DELETE /v2/me` or by an admin, doesn't end the
deleted user's access tokens. Until a token expires, a request with it to a
route that provisions users, such as `GET /v2/me` or a saved-records route,
creates a new, empty standard account for its identity. Likewise, an Auth0
user left in Auth0 after a 502 can still sign in, and its first request gets
a new, empty standard account.

Each deletion is recorded, once the data is deleted and before the Auth0
users are removed, as the INFO runtime event `admin_deleted_v2_user_account`
with `admin_v2_user_id` and `v2_user_id`, the admin's and the deleted user's
v2 user UUIDs. It is a runtime event rather than a standard-library log record
because the deployed process keeps the root logger at WARNING, which drops
INFO records. Neither it nor the Auth0 warnings record an email, a subject or
a token.

`scripts/set_v2_user_type.py --email <address> --user-type <type>` sets the
type of the one signed-in user whose own or any identity's email is exactly
that address, ignoring case, and records the change with `source = script`
and no admin. It connects as the runtime role with the deployed Public API's
settings (`V2_RUNTIME_DATABASE_URL` or
`V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE`, `V2_SUPABASE_PROJECT_REF`,
`V2_SUPABASE_ENVIRONMENT`), and refuses an address with no signed-in user, or
several, and the last admin's demotion. A person's user exists only after
their first signed-in request to the detailed-save routes. Like an admin's
change, the script's change emails the user (below), and the script says
whether it did and, if not, why (for example `no_verified_email`). That needs
the `POSTMARK_*` settings, and the `AUTH0_USER_PROFILES_*` settings with
`PUBLIC_API_AUTH_ISSUER` and `PUBLIC_API_AUTH_AUDIENCE`.

### Email invitations

An admin invites an email address to become an author or admin; the person
signs in, or signs up, through Auth0 and the app accepts the invitation for
them. No email address of a user is stored: the invitee's is read from Auth0
when they accept.

| Route | What it does |
| --- | --- |
| `POST /v2/admin/invitations` `{"email": …, "user_type": "author" or "admin"}` | Creates the invitation (201), then emails its link. `email` is stripped and must be one address (an `@` with text on both sides, no whitespace, `<` or `>`, at most 320 characters). An open invitation to the same address, compared ignoring case, is revoked first. |
| `GET /v2/admin/invitations?offset=&limit=` | Open invitations (neither accepted nor revoked), newest first, expired ones included. |
| `POST /v2/admin/invitations/{invitation_id}/resend` | A new link and a new 7-day expiry, the caller as its inviting admin, and the email again; 404 unless the invitation is open. An expired one can be resent. |
| `DELETE /v2/admin/invitations/{invitation_id}` | Revokes it (204); 404 unless it is open. |
| `POST /v2/me/invitations/accept?country_id=` `{"token": …}` | Signed-in users only (401 for the unauthenticated-user header). Accepts it; see below. |

An invitation item is `{id, email, user_type, invited_by_user_id, created_at,
expires_at, expired, last_sent_at, last_send_error}`. `last_sent_at` is when
Postmark accepted the email with the current link; `last_send_error` names
why the last send failed, as `not_configured`, `timeout`,
`connection_error`, `http_<status>`, `postmark_<ErrorCode>` (`postmark_406`
for an address Postmark suppresses) or `secret_unavailable`. A failed send
still answers 201 or 200, and the invitation stays open for a resend.

Each invitation's token is 32 random bytes from `secrets`, URL-safe base64,
sent only in the email's link, `<POLICYENGINE_APP_URL>/invitations/accept#token=<token>`:
in the fragment, which browsers never send to a server. `user_invitations`
stores only its SHA-256 digest, in hexadecimal. A resend replaces it, so the
earlier link finds no invitation.

Acceptance first reads the signed-in identity's profile from the users'
Auth0 tenant by its Auth0 user ID, through the `AUTH0_USER_PROFILES_*`
client (503 `auth0_unavailable` without those settings or when Auth0 can't
answer; the app tries again). An identity from another issuer, or one Auth0
doesn't know, has no verified email. Then, in one transaction, the caller's
user is provisioned as on any first signed-in request, the user-type change
lock is taken, and these are checked in order, each refusal naming its
`code` next to `status` and `message`:

| Status | `code` | When |
| --- | --- | --- |
| 410 | `invitation_not_found` | No invitation has the token's digest. |
| 410 | `invitation_revoked` | It was revoked, or replaced by a newer invitation to the address. |
| 410 | `invitation_accepted` | It was accepted already. |
| 410 | `invitation_expired` | Its 7 days have passed. |
| 409 | `inviter_not_admin` | Its inviting admin is no longer among the admins read after the lock. |
| 409 | `email_not_verified` | Auth0 has no verified email for the user; it may after they open Auth0's verification email. |
| 403 | `email_mismatch` | The verified email isn't the invited address, compared whole and ignoring case. The invitation stays open. |

Otherwise the invitation is marked accepted by the user, and the user gets
its type unless they already have it or a higher one: an invitation never
lowers a type, so the last-admin rule can't apply. A change is recorded with
`source = invitation` and the inviting admin as `changed_by_user_id`. The
response is `{user_type, previous_user_type, type_changed}`. Nothing changes
when any check refuses. Deleting an account deletes the invitations it
accepted, whose address was the user's own; the invitations an admin sent
are kept without the admin. An invitation that is never accepted keeps its
address until someone deletes it.

### Type-change emails and the notice

After a type change commits, through an admin's `PATCH`, an invitation or
the script, the user, and only the user, is emailed. The address is the
first verified Auth0 email among the user's identities from the users'
issuer, most recently seen first, read then and never stored; an
acceptance uses the address it already read. When there are no `POSTMARK_*`
settings, no user profile settings, no verified email, Auth0 can't answer,
or the send fails, nothing is sent and the WARNING
`user_type_change_email_not_sent` names only the v2 user ID and a cause
(`not_configured`, `no_user_profiles`, `no_verified_email`,
`profiles_unavailable`, or the sender's cause); an unsent invitation is the
WARNING `user_invitation_email_not_sent` with the invitation's ID. A failed
email never undoes or fails the change, and there is no queue: an admin
resends an invitation instead.

`GET /v2/me` answers `result.latest_type_change`, `{id, previous_user_type,
user_type, changed_at}`, for the user's most recent change until
`POST /v2/me/type-changes/{type_change_id}/dismiss?country_id=` (204;
signed-in users only; 404 for a change that isn't the caller's) sets its
`dismissed_at`. It is null when the user's type never changed, once the most
recent change is dismissed (an older one doesn't come back), and for a
signed-out browser. `PATCH /v2/me` answers only `result.item`.

### Sending through Postmark

`policyengine_api/libs/postmark_email.py` sends each email with Postmark's
`POST https://api.postmarkapp.com/email/withTemplate`, on the `outbound`
transactional message stream, from `POSTMARK_SENDER_ADDRESS`, with the
template alias and its data:

| Template alias | To | Template data |
| --- | --- | --- |
| `user-invitation` | The invited address | `user_type`, `accept_url`, `expires_at` (for example `19 November 2026, 14:05 UTC`), `app_url` |
| `user-type-changed` | The user's verified Auth0 email | `previous_user_type`, `user_type`, `promoted` (the new type has more permissions), `app_url` |

A timeout, a connection error, 429 or a 5xx is tried again, three attempts in
all, after waits of 0.5 and 1 second, within the request; a retried timeout
may send an email twice. Any other answer, such as 422 with Postmark's own
error code, is final. Postmark keeps the templates and their layout, delivers
to the recipient's mail server, signs with DKIM, suppresses addresses that
bounced or complained, and logs each message, so the Public API does none of
that. The templates are created on each environment's Postmark server
(C3 · 14).

## Provisioning strategies

`services/v2/identity` selects an `AccountProvisioningStrategy` from the
principal's type (`account_provisioning_for`). Each strategy has
`find_in_session` (no writes), `resolve_in_session(..., country_id)` (may
provision), and `resolve_for_read_in_session`. `find_principal_user_in_session`,
`resolve_principal_user_in_session`, and
`resolve_principal_user_for_read_in_session` dispatch to it.

- **`StandardAccountProvisioning`** maps `(issuer, subject)` to `users.id`
  through `user_identities`. The first request of any kind, read or write,
  inserts a standard user (with `primary_country` from `country_id`) and the
  identity. A concurrent first request loses `UNIQUE(issuer, subject)`, rolls
  back its savepoint, and re-reads, so exactly one user is created.
  `last_seen_at` is written at most hourly. Email is stored only when
  `email_verified` is true; it is never unique and never used for linking. No
  legacy user is adopted implicitly.
- **`UnauthenticatedAccountProvisioning`** provisions only on a write. It
  inserts `users(id=<browser UUID>, user_type='unauthenticated')` with
  `ON CONFLICT (id) DO NOTHING`, then re-reads the row `FOR SHARE`. Concurrent
  first writes therefore create exactly one user. The share lock holds until
  the write commits, so a conversion at sign-in waits for the write, and a
  write waits for a conversion in progress and then sees its result. If the
  user was deleted between the insert and the re-read (by its own account
  deletion, or a merge at sign-in), the insert runs once more. A row that
  turns out to be a signed-in user's gets the 401 above.

**Reads never provision an unauthenticated user.** An absent one behaves as a
user with no records: lists are empty, gets return 404, `GET /v2/me` returns
404, and `GET /v2/me/export` returns `user: null` with empty lists. Creates,
PATCH, and DELETE of association records are writes and provision it. PATCH
and DELETE on a record it does not own still return 404.

## Conversion and merge

`POST /v2/me/upgrade?country_id=us|uk` calls
`convert_unauthenticated_user_in_session(session, unauthenticated_user_id=...,
principal=..., country_id=...)` in one transaction. It first locks the
browser's `users` row `FOR UPDATE`, but only while that row is
unauthenticated: a signed-in user's row is never locked.

| State | Outcome | What happens |
| --- | --- | --- |
| The identity has no user yet; the browser's unauthenticated user exists | `converted` | The `user_identities` row (issuer, subject, verified email) is inserted pointing at the browser's `users.id`; the user becomes `standard` with `primary_country = country_id`. The ID is unchanged, so every association stays owned. |
| The identity already belongs to signed-in user S; the unauthenticated user exists | `merged` | Every row of `user_policies`, `user_dynamics`, `user_household_associations`, `user_simulation_associations`, and `user_report_associations` owned by the unauthenticated user moves to S with its ID, contents, and timestamps unchanged; then the unauthenticated user is deleted. S keeps its stored type. |
| No unauthenticated user with that ID | `none` | The identity's user is resolved, or provisioned, as on any request. |
| The ID names a signed-in user (already converted, or anyone else's) | `none` | That user is never touched; the identity's user is resolved as on any request. |

Every uniqueness on the association tables includes the row's ID
(`client_ref` and its per-user constraints were removed), so a merge never
conflicts. Association IDs do not change, so a report's `user_policy_id` link
stays valid. Each table's rows move in one `UPDATE`, user-household
associations before user-report associations. A `user_report_user_households`
row, which links a user-household association to a society-wide user-report
association for a year, names both associations together with their owner,
through keys with `ON UPDATE CASCADE` that PostgreSQL checks when the
transaction commits (`DEFERRABLE INITIALLY DEFERRED`): the first update's
cascade gives the row the new owner, the second gives its user-report
association that owner too, and the commit finds both keys valid.
`legacy_user_mappings` and `legacy_user_policy_mappings` belong only to
signed-in users and are untouched.

Concurrency on Postgres:

- Concurrent upgrades of one browser run one at a time behind the
  `FOR UPDATE` lock. The first converts (or merges); the rest find a signed-in
  user and return `none`.
- A first sign-in racing an upgrade, or two browsers upgrading into a new
  account at once, are reconciled by `UNIQUE(issuer, subject)`: the identity
  insert that loses merges into the winner's user instead.
- A signed-out write in progress holds its share lock, so the upgrade waits
  for it and then moves its record too. A signed-out write that starts during
  the upgrade waits and then gets 401 (converted) or starts a new
  unauthenticated user (merged).
- Deleting an unauthenticated account matches only `user_type =
  'unauthenticated'`, so a deletion racing a conversion never deletes the
  converted signed-in user.

## Security notes

- **The browser UUID is a bearer credential.** Whoever presents it acts as
  that browser's unauthenticated user. Keep it out of URLs (it travels only in
  the header) and out of logs. The Public API never logs it: unauthenticated
  provisioning and deletion log only `user_type`, the upgrade logs only its
  outcome, request logs carry the path without the query string and never the
  headers, and `UnauthenticatedPrincipal` and `ResolvedUser` keep the ID out
  of `repr`. Responses still include `user_id` and `id`, but only to the
  credential's owner.
- **An unauthenticated principal never acts on a signed-in user**, including
  the one its own browser converted into (see "User types and credentials").
- **Anyone can mint unauthenticated users.** Any new UUID creates one on its
  first write, without signing in. Only edge throttling bounds how fast one
  client can create users and rows: the proposed per-IP write throttle
  (`docs/migration/armor/proposed/20261012-pol-api-lb-stage-12a-user-writes.yaml`).
  The request and field bounds below limit what each write stores.

## What else changed

- **Ownership.** Request bodies and queries never accept `user_id`; the owner
  always comes from the credential. Another user's record returns 404.
- **v1 references.** `user-policies`, `user-simulations` and `user-reports`
  accept a `legacy_*_id` (a country-scoped v1 database ID). A batched,
  read-only SQLAlchemy connector checks it against the v1 mapped models in a
  short transaction, closed before the v2 transaction opens. A missing
  reference returns 422.
  - `user-policies` also accepts the v2 `policy_id`. With only a legacy ID,
    the v2 reference is filled from `legacy_policy_mappings` when a mapping
    exists. Changing the legacy ID re-resolves the v2 reference, or clears it.
  - `PATCH /v2/user-policies` also accepts `policy_id`, which must name a v2
    policy in the row's country. Supplied alone, it points the row at that
    policy and clears `legacy_policy_id`, so an edited reform keeps its saved
    ID, name and creation time. Supplied with `legacy_policy_id`, both are
    stored, and `policy_id` must be the mirror copy of that v1 policy when
    one exists.
  - `POST` and `PATCH /v2/user-households` name a household only by
    `household_id`, which must name a v2 household in the row's country. A
    body with `legacy_household_id` returns 422, as any unknown field does.
    Rows saved with a `legacy_household_id` keep it: they are still returned
    with it, can be listed by it (`GET
    /v2/user-households?country_id=&legacy_household_id=`), renamed and deleted, and a
    `PATCH` with `household_id` points the row at that household and clears
    it.
  - `user-simulations` and `user-reports` accept only legacy IDs in 12A.
- **Stage 10 mirror rows.** A `user_policies` row with a
  `legacy_user_policy_mappings` entry returns 409 on PATCH and DELETE. The
  mirror projection now also records `legacy_policy_id`.
- **Request bounds.** Every `/v2/me*` and `/v2/user-*` write rejects a body
  over 256 KiB with 413. FastAPI reads and parses the whole JSON body before
  any dependency runs, so this check does not limit what is read or parsed;
  Cloud Run's 32 MiB request limit does. The check is a dependency that runs
  after authentication, so an oversized body gets 413 before any
  body-validation error is reported and before any service or database work,
  which bounds what can be stored. Caller fields are also bounded:
  `description` and `source_note` at 10,000 characters, report `provisions` at
  64 KiB serialized (a saved report keeps only the path and growth settings of
  each indexed change, since D1 · 10), and the report `validation` snapshot at
  500 calibration matches and 200 scorecard programs, with bounded strings (64
  to 1,024 characters). `provenance` was already bounded (enumerated fields and a
  2,048-character `ref`). Every user-route float and JSON value also rejects
  NaN and Infinity with 422: Python's JSON parser accepts them but Postgres
  JSONB cannot store them.
- **Account editing.** `PATCH /v2/me` returns 403 ("Sign in to edit your
  account details.") for an unauthenticated principal.
- **Account deletion.** For a signed-in user, when the Management API is
  configured, `DELETE /v2/me` first reads the client secret from Secret
  Manager and obtains a Management token. If either fails, it returns 503 with
  nothing deleted. It then deletes the user's `legacy_user_mappings` rows
  (RESTRICT FK), then the user (identities and associations cascade), then the
  Auth0 user of each of the user's sign-in identities, trying every one even
  after one fails. A 401 from Auth0 drops the cached token and retries once
  with a fresh one. If any Auth0 deletion still fails after the data is gone,
  the route returns 502, and `auth0_user_deletion_failed` logs how many Auth0
  users remain, without their subjects. A retry with the same token is safe:
  it finds no user and deletes only the Auth0 user of the token's own
  identity, so an Auth0 user of another identity that failed stays and must
  be deleted in Auth0. The Management settings are read only for
  this route and admins' `DELETE /v2/admin/users/{user_id}` (see
  [Admins' account deletions](#admins-account-deletions)), which deletes
  another user's account the same way. For an unauthenticated user,
  `DELETE /v2/me` deletes the user and
  its associations, never builds the Auth0 client, and returns 204 even when
  the user does not exist.
- **Removed before release: browser imports.** The earlier design kept
  signed-out work in browser storage and copied it in at sign-in through
  `POST /v2/me/imports`, idempotent on a per-user `client_ref`. That route,
  its services, validators, types, response models, tests, and contract
  entries, the `client_ref` field on every association input and response,
  and the `client_ref` columns and their `UNIQUE(user_id, client_ref)`
  constraints are all gone. A request to the old import path now gets the
  v2 catch-all's 405.

The wire contract (fields, statuses, nested report types) is the Stage 12A HTTP
contract shared with `policyengine-app-v2`. The generated route inventory is in
`docs/engineering/migration-contracts.md`.

| Route | Signed in (bearer token) | Signed out (unauthenticated-user header) |
| --- | --- | --- |
| `GET /v2/me?country_id=` | 200; provisions on first call | 200, or 404 before the first saved record |
| `PATCH /v2/me` | Updates `first_name`, `last_name`, `primary_country` | 403 |
| `GET /v2/me/export` | The user and every association, all countries | The same; `user: null` and empty lists before the first saved record |
| `POST /v2/me/upgrade?country_id=` | Requires the header too (422 without it); `{"item": MeItem, "outcome": ...}` | 401 (a bearer token is required) |
| `DELETE /v2/me` | 204; deletes data, then the Auth0 user when configured; 409 for the last admin, deleting nothing | 204; deletes data, never calls Auth0 |
| `/v2/user-policies`, `/v2/user-dynamics`, `/v2/user-households`, `/v2/user-simulations`, `/v2/user-reports` | POST (201), list, GET, PATCH, DELETE (204), owner-scoped | The same; reads never provision |
| `/v2/user-reports/{id}/households`, `/v2/user-reports/{id}/households/{link_id}` | List and add the user-household associations linked to a user-report association of an economy report or budget window (201; 200 for a link already stored), PATCH `current_run_id`, DELETE (204); owner-scoped | The same; reads never provision |
| `GET /v2/shared-reports/{id}?country_id=` | No credential: any user's saved report in that country, without its owner (404 when none) | The same |

### Shared reports

A saved report's ID is its shareable link, so `GET /v2/shared-reports/{id}`
takes no credential and sits outside the authenticated user-report router. It
never provisions a user. Its item is `{id, country_id, report_id,
legacy_report_id, name, source_note, provisions, validation,
budget_window_years, baseline_reform, last_run_at, current_run_id,
owner_chooses_run, archived, created_at, updated_at, households}`:

- `user_id`, `user_policy_id`, and `baseline_user_policy_id` are left out;
  the owner and the owner's saved reforms stay private.
- `baseline_reform` is `{"name": ...}` when the report was compared with one
  of the owner's saved reforms, and null otherwise, including after that
  reform is deleted.
- `current_run_id` is the run of the detailed-save report the report's page
  shows, as on the owner's read (D1 · 0a): one of its report runs, or a
  budget window's budget-window run, as `GET /v2/reports/{id}?run_id=` takes
  it. Only the owner sets it, saving the report or with `PATCH`; there is no
  re-run from a shared link.
- `owner_chooses_run` is true when the report's runs change only when its
  owner chooses (D8 · 6): an author's or admin's saved report, a team report,
  or a copy of one of those. The saved report it may be a copy of
  (`copied_from_user_report_id`, on the owner's reads) is left out.
- `archived` is true when the owner took the saved report out of their lists
  in app v3 (F3 · 1), as on the owner's reads. The link still reads the
  report, and app v3 shows its page to every reader, saying it is archived.
  The owner sets it with `PATCH /v2/user-reports/{id}`; saved policies,
  households and dynamics take it the same way, and a team report refuses it
  (400).
- `households` lists the households linked to the user-report association
  while its owner shows them (F7 · 1), and is empty otherwise, exactly as for
  a report with none: nothing in the answer says that a report has households
  its owner doesn't show. The owner sets `show_households` with
  `PATCH /v2/user-reports/{id}`. The owner's reads and an admin's read of the
  owner's saved items answer it, and the read by link leaves it out. Every
  saved report starts with it false, a copy too. The list holds every linked
  household, in the order they were added, including ones added after it was
  turned on, whether or not the report is published. Each entry is the link's
  `id`, the user-household association's `name`, the `year`, the household
  report's `report_id`, the `household_id` it calculates, and
  `current_run_id`, the run of that household report the page shows; the
  owner's `user_id` and `user_household_id` are left out. An update naming
  another report keeps the setting. After the owner turns it off, someone who
  noted a household report's ID can still read that report by its ID, because
  `GET /v2/reports/{report_id}` needs no credential for any report. The owner
  reads their own list, whatever the setting, with
  `GET /v2/user-reports/{id}/households`.
- Anyone holding the ID can read the report's name, source note, and the
  growth settings of its reform's indexed changes (`provisions`). There is no
  shared list or search, and the owner routes stay owner-scoped.

### Published reports

An author or admin publishes one of their saved reports as a public,
read-only page that research posts can link to (D6 · 1). The page is keyed
by the saved report's ID, has an address its author chooses (its slug, E9 ·
1), and shows one succeeded run of the detailed-save report the saved report
names. One row of `published_reports` holds everything about it. Every route
takes `country_id`.

| Route | Who | What it does |
| --- | --- | --- |
| `POST /v2/user-reports/{id}/publication` | The owner, author or admin (403 below author) | Publishes: `run_id`, `slug`, `summary`, `author_ids`, `tags`, `content`, `show_past_versions`, `image_credit`, `hide_header_image`. 201. |
| `GET /v2/user-reports/{id}/publication` | The owner, any type | The page with every version, newest first. |
| `PATCH /v2/user-reports/{id}/publication` | The owner, author or admin | Sets the fields sent; none may be null but `image_credit`, which null removes. |
| `POST /v2/user-reports/{id}/publication/versions` | The owner, author or admin | Moves the page to another succeeded run of its report, as a new version. 201. |
| `DELETE /v2/user-reports/{id}/publication` | The owner, any type | Withdraws the page, deleting its row. 204. |
| `GET /v2/published-reports` | Anyone, no credential | The country's published reports as the research page's cards, a page at a time (`offset`, `limit`; D6 · 2), or with `slug` the one that has or had it. |
| `GET /v2/published-reports/{id}` | Anyone, no credential | The published report, with `run_id` to read an earlier version. |
| `PUT /v2/user-reports/{id}/publication/image` | The owner, author or admin | Uploads the page's card image as the raw body (D6 · 2), replacing any. 200. |
| `DELETE /v2/user-reports/{id}/publication/image` | The owner, author or admin | Removes the card image. 204, or 404 when there is none. |
| `GET /v2/published-reports/{id}/image` | Anyone, no credential | The card image. |

- **Slug** (E9 · 1): the last part of the page's address, such as
  `expanding-the-child-tax-credit`: 1 to 100 characters, lower-case letters
  and digits in words joined by single hyphens, checked for form by the
  routes. Publishing requires one, and API v2 proposes none. No two pages, of
  either country, have the same one: `uq_published_reports_slug` refuses it
  in the database, and the service refuses it first (409, naming the slug).
  When the author changes it, the older one goes to `earlier_slugs` and stays
  the page's: it still finds the page, no other page may take it (409, which
  the service alone checks), and the page may take it back. Withdrawing the
  page frees them all. Every read of a page gives its current slug.
- **Finding a page by its address:** `GET /v2/published-reports` with `slug`
  lists the country's one page that has or had it, or nothing. A card whose
  `slug` differs from the one asked for has moved to it. A page of the other
  country isn't listed.
- **Runs:** a version names one run: a report run of an economy or household
  report, or a budget-window run of a budget window. It must have succeeded
  (409 otherwise) and be one of the report's runs (404 otherwise). A page
  shows each run at most once (409), so a version is named by its `run_id`.
  Running the report again never moves the page. The row names the run the
  page shows now (`report_run_id` or `budget_window_run_id`, and
  `run_published_at`), which can't be deleted; `earlier_runs` lists the ones
  before it, newest first, which the database doesn't keep, each with the
  household runs and charts its cards showed (`cards`). One that is gone
  is left out of the page's versions.
- **Fields:** `summary` is 1 to 300 characters; `author_ids` are 1 to 10 IDs
  from the website's `authors.json`, and `tags` up to 20 of its topic and
  location tags, both lower-case words joined by hyphens and checked for
  form only. `content` is an ordered list of at most 100 blocks, Markdown
  (`{"type": "markdown", "markdown": ...}`, at most 20,000 characters,
  rendered without raw HTML) or an output card
  (`{"type": "output", "output": <key>}`, by app v3's key, each at most once
  for the report itself, for each household and for each variable a chart
  draws); a card left out is removed. The arrangement, the texts, the captions
  and the households' names serve every version; the household runs and charts
  belong to one version each. Request bodies are at most 16 MiB.
- **A card's layout** (E9 · 1) is in its block: `width` is `full`, the width
  of the page's text and the default, or `half`; `side_text`, the Markdown
  beside a half-width card (at most 20,000 characters, not only blanks), is
  required with `half` and refused with `full`; and `caption`, one line of
  Markdown below the card, is at most 500 characters and not only blanks.
  Every read gives all three; a block stored without them reads as `full`
  with two nulls. A Markdown block takes none of them.
- **A card's household** (F7 · 3): `household` shows one of the saved report's
  households, by its household report (`report_id`), a succeeded run of that
  report (`run_id`), and what the page calls it (`name`, 1 to 255 characters,
  not only blanks). The page shows a household only when its author adds a
  card for it, whatever the saved report's link shows, and it keeps the
  household, its run and its name as they are until the author changes the
  card: renaming the household, running it again, editing its inputs, taking
  it off the saved report or deleting it changes nothing on the page. An edit
  or a new version may keep a household the page already names; any other must
  be on the saved report now.
- **A card's chart** (F7 · 3): `chart` draws one `variable` of the household's
  run, or of the page's own run on a published household report, whose charts
  name no household. `across_earnings` names each side's calculation with the
  head's employment income varied, and `at_own_earnings` each side's at the
  household's own earnings, or is null. Each has `baseline` and `reform`,
  which is null for a report without a reform. They are IDs of
  `household_run_calculations`, which `POST
  /v2/reports/{report_id}/runs/{run_id}/household-calculations` started:
  publishing starts no calculation and copies no result.
- **What a card's IDs are checked for:** they are inside JSON, where no foreign
  key holds them, so publishing, an edit that sends `content` and a new
  version check them, and the database's API role can't delete what they name.
  404 for a household report that is neither on the saved report nor on the
  page, a run that isn't that report's, and a calculation that isn't of its
  run's side; 409 for a run or a calculation that hasn't succeeded, a
  calculation without the chart's variable, one without an axis where the
  chart is across earnings, one with axes where it shows the household's own,
  a chart without the reform of a run that has one, and a chart that names no
  household on a society-wide report's page. Which input a calculation across
  earnings varies, and whether both sides' axes are the same, isn't checked:
  the caller names calculations that vary the head's employment income alike.
- **Past versions:** with `show_past_versions`, readers may open the page's
  earlier versions; turned off, those stay stored and only the newest can
  be read. An earlier version answers the page's content as it is now, with
  the household run and chart it showed in each card that is the same card
  (the same key, household report and variable), and without a household's
  card or a chart it didn't show. A card taken off the page is in no version.
- **A new version's content** (F7 · 3): `POST …/publication/versions` may send
  `content`, never null, which replaces the page's in the same transaction,
  such as with each household's newer run and charts. Without it, the page
  keeps its content. That is refused (404) for a published household report
  whose page has a chart, which would be of the run before.
- **Refusals:** a saved report is published once (409). One that names only
  a v1 report output, or has no name (the page's title) or only blanks,
  can't be published (409). An edit sends at least one field, none as null
  but `image_credit`.
- **The public read** answers the page's title (the saved report's name),
  summary, author IDs, tags and content; its card image's credit and
  `hide_header_image`; the saved report's source note,
  validation, budget window, the name of the reform it was compared with and
  `archived`, as the shared read gives it;
  the version read and the versions a reader may open, each
  with its run's versions and when the page moved to it; and the report
  with that version's run, as `GET /v2/reports/{id}?run_id=` answers it,
  labelled with the title. The owner, the saved report's `description` (the
  owner's notes), the owner's saved-reform IDs and `last_run_at` are left
  out. It never provisions a user.
- **Deletes and repointing:** `published_reports` has a composite foreign
  key `(user_report_id, report_id)` to `user_report_associations (id,
  report_id)`, `ON DELETE CASCADE`, `ON UPDATE RESTRICT`. Deleting the saved
  report, or its owner's account, deletes the page. Repointing a published
  saved report to another report, or clearing or blanking its name (the
  page's title),
  is refused (409) until the page is withdrawn. The run a page shows can't
  be deleted.
- **The listing** (D6 · 2) is for the website's research page
  (`policyengine.org/{country}/research`), which lists published reports
  among its posts. Each card has `id` (the saved report's ID), `slug`,
  `title` (the saved report's name), `summary`, `author_ids`, `tags`,
  `report_data_last_modified` and `image`. `report_data_last_modified` is
  when the page last moved to a newer run (`run_published_at`); an
  edit of its text or card image changes the page reads' `updated_at`, not
  it. The newest report data comes first, and the page is the shared
  `items`, `offset`, `limit` (100 by default, at most 500) and `has_more`.
  A card names nothing of the owner's, and the listing reads neither a
  page's content nor its image's bytes.
- **Card images** (`image_media_type`, `image_sha256` and `image_data`,
  D6 · 2): a page has at most one, which the research page's listing card shows. It is a PNG, JPEG or
  WebP of at most 1 MiB (413 above), recognised by its first bytes, which
  the request's `Content-Type` must name (415 otherwise); never SVG, which
  can carry scripts. Uploading or removing it sets the page's `updated_at`,
  and withdrawing the page, deleting its saved report or deleting the
  owner's account deletes it. The owner's read and the public read give
  `image`: its `media_type` and `sha256`, or null. The image read's ETag is
  the SHA-256, `Cache-Control` is `public, max-age=300`, a matching
  `If-None-Match` gets 304 without the image's bytes being read, and
  `X-Content-Type-Options: nosniff` and
  `Content-Security-Policy: default-src 'none'; sandbox` keep a browser
  from treating it as anything but an image. Images are sent without gzip,
  since PNG, JPEG and WebP are compressed already; replacing or removing an
  image doesn't read the stored bytes either, and no read of a page does.
- **The card image's credit and placement** (E9 · 2a), as a research post's
  `imageCredit` and `hideHeaderImage`: `image_credit` is one line of plain
  text, 1 to 300 characters and not only blanks, or null for none; an edit
  removes it by sending null, the one field an edit may send as null. A page
  shows it only while it has a card image, and it stays when the image is
  removed. With `hide_header_image`, false unless sent, the card image shows
  only on the research page's card, not at the top of the page. The owner's
  read and the public read give both; the listing's cards give neither.
  Every page stored before revision `05a689b9d2c7` reads a null credit and
  false.
- **Locks:** a publish and the saved report's PATCH lock the saved report's
  row, and a page's edit, move and withdrawal, and its card image's upload
  and removal, lock the page's, so each waits for another write of the same
  row to finish.
- **Not yet in the export:** `GET /v2/me/export` and admins' saved-items read
  don't include published pages.

### Saved detailed-save simulations and reports

`POST` and `PATCH` on `/v2/user-simulations` and `/v2/user-reports` take a
detailed-save `simulation_id` or `report_id` beside the v1
`legacy_simulation_id` and `legacy_report_id`:

- A saved report names a report stored in its country (`reports.country`),
  and a saved simulation a simulation of its country's model
  (`policyengine-<country>`); any other is 404. The check is a `SELECT` in the
  write's own transaction. B1 · 11's `RESTRICT` foreign keys refuse a record
  deleted between the check and the write, and that SQLSTATE 23503 on the key
  is answered as 404 too.
- v1 report and simulation numbers are not connected to detailed-save
  records, so a request naming both kinds of reference, or an update that
  would leave a saved record naming both, is 400. Only the production
  migration writes saved records holding both. A record holding both can
  still be renamed.
- Neither reference can be set to null. An update naming a detailed-save
  report clears the API v1 report number of a saved report that names only an
  API v1 report. For one the production migration left holding both, an
  update naming another detailed-save report clears the number, and one naming
  the same report keeps both. An update naming an API v1 report number for a
  saved report that names a detailed-save report is 400. No route looks a
  detailed-save record up by its v1 number, and no read starts a run.
- A detailed-save report stores its own budget window
  (`reports.budget_window_size`), so a saved report naming one gives the same
  `budget_window_years`, or null for a report without a window of two or more
  years (a saved report stores a one-year window as null). Anything else is
  400, on create and on any update naming `report_id` or
  `budget_window_years`. The write reads the report it names once, in its
  transaction, and checks the window and any `current_run_id` against that
  read: on create when it names one, and on an update that supplies
  `report_id`, `budget_window_years` or `current_run_id`. An update that
  supplies one of the last two without `report_id` reads the report the saved
  report already names, and answers 404 if the country has none. A saved v1
  report keeps the `budget_window_years` it is given.

`MeItem` is `{id, user_type, primary_country, first_name, last_name, email,
created_at}`; `user_type` is `unauthenticated` or the signed-in user's stored
type (`standard`, `author` or `admin`), and
`primary_country` is null only for an unauthenticated user. The upgrade
response is
`{"status": "ok", "message": null, "result": {"item": <MeItem of the signed-in
user>, "outcome": "converted" | "merged" | "none"}}`.

Status conventions follow the existing v2 routes. Schema, query, and header
validation failures return 422 (`Invalid API v2 request`). Contradictory
references, such as a body and query `country_id` mismatch, return 400.
Unknown v1 references, and a `user_policy_id` that is not the caller's, return
422 with a specific message. Mirror-owned rows return 409. Oversized bodies
return 413.

## Schema (one autogenerated revision)

Revision `fbb7488ebe8a` (`link signed-in users to v1-anchored associations`,
parent `91af4fc8d8c1`) was regenerated, under the same revision ID, with
`uv run alembic -c alembic-v2.ini revision --autogenerate --rev-id fbb7488ebe8a`
from the final SQLModel metadata. It has no post-generation corrections.

- `users`: adds `user_type varchar(16)` NOT NULL with server default
  `'standard'`, so every existing row and every insert by an earlier Public
  API revision is standard. `primary_country` becomes nullable. Adds
  `ck_users_user_type` (`user_type IN ('unauthenticated', 'standard')`) and
  `ck_users_standard_primary_country`
  (`user_type = 'unauthenticated' OR primary_country IS NOT NULL`);
  `ck_users_primary_country` is kept.
- `user_identities` (new): `id`, `user_id` → `users.id` CASCADE, `issuer` and
  `subject` text, `email varchar(320)` nullable, `created_at`, `last_seen_at`;
  `uq_user_identities_issuer_subject`; `ix_user_identities_user_id`.
- `user_policies`: `policy_id` nullable (composite FK kept, `MATCH SIMPLE`);
  adds `legacy_policy_id bigint`, `baseline` (CHECK `current-law` /
  `current-policy`), and `provenance jsonb`. Adds
  `ck_user_policies_policy_ref` and an index on
  `(country_id, legacy_policy_id)`.
- `user_household_associations`: the same pattern with
  `legacy_household_id`.
- `user_simulation_associations` and `user_report_associations` (dormant, so
  reshaped): the foreign keys to v2 `simulations` and `reports` and the old
  `(user_id, simulation_id|report_id)` uniques are dropped. Each gains
  `country_id` (NOT NULL, CHECK), `name`, `description`, a legacy ID, a
  reference CHECK, `UNIQUE(id, country_id)`, and listing indexes. Reports also
  add `user_policy_id` → `user_policies.id` ON DELETE SET NULL (the saved
  reform the report was run from), `baseline_user_policy_id` →
  `user_policies.id` ON DELETE SET NULL (the saved reform it was compared
  with, when not current law; the baseline's name is that reform's name, so no
  label is stored), `source_note`, `provisions jsonb` (the growth settings of
  each indexed change in the report's reform: its `path` and its `growth`,
  `growth_start`, `growth_base`, `growth_round_to` and `growth_round` keys,
  which app v3 reads to reopen the change as indexed; rows saved before D1 · 5
  hold full copies of the reform's changes, which reads return as those
  settings; project 17 moves the settings into policies and drops the column),
  `validation jsonb`, and `budget_window_years smallint` (the years of the
  budget window run with the report, from its year; NULL for none, otherwise 2
  to 75 by `ck_user_report_associations_budget_window_years`, matching the
  economy route's limit).
- The old `country` and `label` columns on those two tables are retired but
  kept: `country` becomes nullable and nothing reads or writes either column.
  The previous Public API revision still maps them, so dropping them would
  break it during the deploy window or an application rollback (see
  "Rollback").

The models drop the `user_associations` relationships from v2 simulations and
reports. `V2_ALEMBIC_HEAD_REVISION` was `fbb7488ebe8a` when Stage 12A shipped.

### Reshape safety

The reshape requires `user_simulation_associations` and
`user_report_associations` to be empty. Adding a NOT NULL `country_id` also
fails naturally when rows exist, following the Stage 11 precedent. The
read-only qualification command reports all four association row counts. It
stops when the revision is pending and a dormant table holds rows:

```bash
V2_MIGRATION_DATABASE_URL=... V2_SUPABASE_PROJECT_REF=... V2_SUPABASE_ENVIRONMENT=... \
  uv run python -m policyengine_api.data.v2.user_association_migration_qualification
```

It uses SQLAlchemy in a Postgres read-only, rolled-back transaction and never
prints the URL. `seed-v2-database.yml` runs it, through
`scripts/qualify_v2_user_association_migration.py`, before every schema
upgrade. Before merging, an operator should run it read-only against staging
and production and confirm both dormant tables are empty.

### Rollback

Roll forward whenever possible. The schema lets the previous Public API
revision run (see "Schema compatibility" below), but that revision serves
`/v2/user-policies` and `/v2/user-households` without authentication: any
caller can list a user's saved items by `user_id`, read, rename or delete one
by record ID, and create rows for any user. Rolling the application back
would therefore hand users' saved work to anyone.

While any instance runs a revision older than the admin routes (during a
deploy, or after an application rollback), the last admin's `DELETE /v2/me`
there is neither refused nor serialized with type changes, so it can leave no
admin; `scripts/set_v2_user_type.py` makes another admin afterwards.

- **Before any user-owned record exists, an application rollback is safe
  without a database downgrade.** Signed-out saving needs no configuration, so
  treat user-owned records as existing from the moment this revision serves
  traffic in an environment.
- **Once any user-owned record exists, signed in or not, an application
  rollback must apply the Stage 12A rollback guard first**
  (`docs/migration/armor/proposed/20261013-pol-api-lb-stage-12a-rollback-guard.yaml`):
  1. Create the Cloud Armor rule that denies `/v2/me*` (including
     `/v2/me/upgrade`) and `/v2/user-*` with 403 at the load balancer.
  2. Set the Cloud Run service's ingress to `internal-and-cloud-load-balancing`,
     because `*.run.app` URLs bypass Cloud Armor.
  3. Shift traffic to the previous revision, and check that
     `https://api.policyengine.org/v2/user-policies?country_id=us` returns 403.
  4. Remove the guard and restore ingress only after a Stage 12A-or-later
     revision serves all traffic again.

  While the guard is in place, saved work is unavailable, signed in or not:
  app v3 shows its account error and saves fail. v1 routes and the `/v2`
  metadata, policy, and household routes are unaffected. Run.app URLs, which
  CI smoke tests use, are closed too. Staging is not behind the load balancer
  and holds only test accounts, so it needs no guard.
- **Nothing else in the previous revision exposes Stage 12A data.** Its native
  routes were checked one by one: only `/v2/user-policies` and
  `/v2/user-households` (all five operations each) read or write user
  association rows. `/v2/me*`, `/v2/user-simulations`, and `/v2/user-reports`
  do not exist there and fall through to its 404 handler. `/v2/policies` and
  `/v2/households` serve shared v2 artifacts that Stage 12A does not change.
  Its Flask v1 routes read and write only Cloud SQL. Its Stage 10 saved-policy
  mirror reads and writes only legacy transition users (standard users found
  through `legacy_user_mappings`); no signed-in or unauthenticated user is
  ever one of them, because Stage 12A never adopts a legacy user.
- **Behind the guard, one more previous-revision gap does not matter.** Its
  `/v2/user-policies` and `/v2/user-households` responses require a non-null
  `policy_id` / `household_id`, so any response that includes a legacy-only
  row (a v1 reference with no v2 copy) fails with 500.
- **A database downgrade is lossy.** It restores NOT NULL on `policy_id`,
  `household_id`, `simulation_id`, `report_id`, `country`, and
  `users.primary_country`, so it fails while legacy-only rows, any simulation
  or report associations, or any unauthenticated user exist. Removing them
  first deletes users' saved work. From the head, the later revisions'
  downgrades run first: the users' saved dynamics revision (`d417fe8b1b17`)
  drops every saved dynamic, the report column drops revision (`4e30076d4b9f`) adds
  the dropped report columns back empty, the cliff impacts revision (`bc334f9877b7`) drops
  every simulation run's cliff results, the dynamics revision
  (`9d1d12a7ac58`) needs `dynamics` empty, the user invitations revision
  (`f519a77ba122`) drops
  every invitation and dismissal and needs no change with source
  `invitation`, the shared reports revision (`94dc43079186`) drops
  every user's report-run record, every simulation and report key, the runs'
  `forced` markers, the window runs' .py versions and the one-unfailed-run
  indexes, and needs no report or report run to exist, since the report column
  drops revision restored their labels and triggers empty, the
  user type changes revision (`970be5d29283`) drops every recorded change,
  the user types revision (`617f531f1506`) needs no
  author or admin, and the simulation runs revision (`1356f658347d`) needs
  `simulations` empty.

### Schema compatibility

The revision is additive (expand-only) for everything the previous Public API
revision maps: it drops no table or column, and it adds no required column
without a server default to any table that revision writes. The only new
required columns are `country_id` on the simulation and report associations,
which that revision maps but never inserts into, and `users.user_type`, whose
server default makes every user the previous revision creates (its Stage 10
transition users, which always have a primary country) standard, so both new
`users` checks pass. Relaxing `users.primary_country` to nullable affects only
unauthenticated users. The previous revision reads `users` only to confirm a
row exists (in its `/v2/user-policies` and `/v2/user-households` creates,
which the rollback guard denies) and through `legacy_user_mappings`; loading a
row with a NULL `primary_country` does not fail there.

The lifecycle test `test_stage_12a_schema_serves_the_previous_revision`
exercises this rather than only comparing columns. It reflects the schema at
the parent revision with SQLAlchemy and upgrades to `fbb7488ebe8a`. Then,
through the reflected parent tables, it does the following for every table the
parent revision maps:

- inserts a row that supplies only the parent's required columns (plus the
  nullable values that the parent's own check constraints demand);
- reads the row back with every parent column;
- rewrites every non-key column;
- deletes the row.

Rows of the two dormant tables are inserted through the Stage 12A tables,
since only new code writes them, and are then read, rewritten, and deleted
through the parent's. The test also deletes, through the parent's `users`
table, a user who owns rows in all four association tables and a
`user_identities` row, and it checks that every one of them cascades away. It
fails if Stage 12A drops a parent column, or adds a required column without a
server default to a table the parent revision writes.

## Settings

No setting is new for signed-out saving: the unauthenticated-user header works
whether or not the Auth0 settings below are present. Without them, bearer
requests keep their 401/503 behavior, and signed-out requests still work.

[Auth0 tenants and tokens](cloud-run-operations.md#auth0-tenants-and-tokens)
lists which tenant issues each token in each environment.

| Setting | Source | Meaning |
| --- | --- | --- |
| `PUBLIC_API_AUTH_REQUIRED` | GitHub variable (`staging`, `production`) | `1` requires issuer and audience; `0` allows them to be absent, so bearer requests answer 401 or 503 |
| `PUBLIC_API_AUTH_ISSUER` | GitHub variable | Issuer URL of the users' Auth0 tenant, normalized to a trailing `/`: the custom domain `https://auth.policyengine.org/` in production, the tenant's own domain `https://policyengine-dev.uk.auth0.com/` in staging |
| `PUBLIC_API_AUTH_AUDIENCE` | GitHub variable | The Public API resource-server identifier |
| `PUBLIC_API_SERVER_CREDENTIAL_REQUIRED` | GitHub variable (optional) | `1` refuses every request without a server credential outside the public routes; unset, empty or `0` (what deploys write by default) serves them. `1` needs `PUBLIC_API_SERVER_AUTH_ISSUER` |
| `PUBLIC_API_SERVER_AUTH_ISSUER` | GitHub variable (optional) | Issuer of server tokens: API v1's own Auth0 tenant (decision 1.1 · 5), for example `https://policyengine-api.uk.auth0.com/` in production and `https://policyengine-api-staging.uk.auth0.com/` in staging. Normalized to a trailing `/`; HTTPS; needs `PUBLIC_API_AUTH_AUDIENCE` and must differ from `PUBLIC_API_AUTH_ISSUER`. Set it to the new tenant's issuer exactly as its OpenID configuration publishes it: the check can't tell that another domain of the users' tenant, such as `policyengine.uk.auth0.com`, names the same tenant. Unset accepts no server token. A client-credentials token from it is a server credential when its permissions hold `internal_api:access`, whatever its client (`policyengine_api.libs.server_credentials`); no setting names the servers ([Giving a server access to API v1](cloud-run-operations.md#giving-a-server-access-to-api-v1)) |
| `AUTH0_MANAGEMENT_DOMAIN` | GitHub variable (optional, `production` only) | Canonical tenant domain (the Management API is not served on custom domains) |
| `AUTH0_MANAGEMENT_CLIENT_ID` | GitHub variable (optional, `production` only) | M2M client with `delete:users` |
| `AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE` | GitHub secret (optional, `production` only) | Secret Manager version holding the M2M client secret |
| `AUTH0_USER_PROFILES_DOMAIN` | GitHub variable (optional, `staging` and `production`) | The users' tenant's canonical domain, for reading users' emails and names for the admin routes; the group needs `PUBLIC_API_AUTH_ISSUER` |
| `AUTH0_USER_PROFILES_CLIENT_ID` | GitHub variable (optional, `staging` and `production`) | Read-only M2M client with `read:users` |
| `AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE` | GitHub secret (optional, `staging` and `production`) | Secret Manager version holding that client's secret |
| `POSTMARK_SERVER_TOKEN_SECRET_RESOURCE` | GitHub secret (optional, `staging` and `production`) | Secret Manager version holding the environment's Postmark server token, read when an email is sent (`POSTMARK_SERVER_TOKEN`, the token itself, is for local use) |
| `POSTMARK_SENDER_ADDRESS` | GitHub variable (optional, `staging` and `production`) | The emails' From address, on a sender signature or domain the Postmark server has verified; may carry a display name |
| `POLICYENGINE_APP_URL` | GitHub variable (optional, `staging` and `production`) | The app's HTTPS address the emails link to, with no query or fragment; the accept page is its `/invitations/accept` |

> **Set the final issuer before the first sign-in.** `user_identities` is
> keyed by `(issuer, subject)`, so `PUBLIC_API_AUTH_ISSUER` must hold its
> final value before anyone signs in to that environment. In production that
> is the custom domain `https://auth.policyengine.org/`, not the tenant's
> `*.auth0.com` domain. Staging's users' tenant has no custom domain, so its
> final value is `https://policyengine-dev.uk.auth0.com/`. Changing the value
> later makes every existing user look new: their next sign-in provisions a new,
> empty account, and their old account and its saved work are orphaned,
> with no sign-in that can read, export, or delete them. Nothing re-keys
> identities automatically.

The two Auth0 groups, `AUTH0_MANAGEMENT_*` and `AUTH0_USER_PROFILES_*`, are
each all-or-none: a domain, a client ID and exactly one client-secret source
(`…_CLIENT_SECRET_RESOURCE`, or `…_CLIENT_SECRET` for local use). Both use
the same client code and token cache; they are separate so that staging can
read users without being able to delete them.

The email settings, `POSTMARK_SENDER_ADDRESS`, `POLICYENGINE_APP_URL` and
exactly one server-token source, are all-or-none too. Without them no email
is sent, each unsent one is a WARNING, and invitations stay open with
`last_send_error` `not_configured`. Invitations can be accepted only with the
`AUTH0_USER_PROFILES_*` settings, and type-change emails need both groups.

`readiness.validate_policy_runtime_configuration` validates the
`PUBLIC_API_AUTH_*`, `PUBLIC_API_SERVER_AUTH_ISSUER`,
`PUBLIC_API_SERVER_CREDENTIAL_REQUIRED`, `AUTH0_MANAGEMENT_*`,
`AUTH0_USER_PROFILES_*` and email settings. Inconsistent values fail
readiness, which the deploy waits on. Request handling reads the
`PUBLIC_API_AUTH_*` settings only for a bearer token, so nothing in them
blocks a signed-out request. `validate_cloud_run_deploy_env.sh` requires
`PUBLIC_API_AUTH_REQUIRED` (`0` or `1`) and checks the issuer, audience, and
all-or-none Management and user profile settings, and it rejects Management
settings outside production, user profile settings without
`PUBLIC_API_AUTH_ISSUER`, a server issuer that isn't HTTPS, lacks the
audience or equals the users' issuer, and
`PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=1` without the server issuer.
It allows the user profile settings in staging and production, and the
email settings there too, all three or none, with an HTTPS
`POLICYENGINE_APP_URL`. `deploy_cloud_run_candidate.sh` writes them to the
revision from each deploy job's `env:` in `push.yml`. The release test step
unsets the `PUBLIC_API_AUTH_*` and `PUBLIC_API_SERVER_*` settings; the
`release-tests` job never receives the `AUTH0_MANAGEMENT_*`,
`AUTH0_USER_PROFILES_*` or email settings.

Every request's `Authorization` header is checked before route matching
(`policyengine_api.request_caller`), so a bearer token sent to any route, not
only a user route, is validated. A token that fails validation, a server
token without `internal_api:access` and two `Authorization` headers get API
v1's plain 401 (`WWW-Authenticate: Bearer`,
`{"status":"error","message":"Authentication is required"}`) before the route
runs; an expired user token is refused there too, so a user route no longer
answers it with `error="invalid_token"`. A bearer token that cannot be checked
gets 503. A signed-in user's valid token passes the check and the user route
checks it again.

A PolicyEngine server whose token passes that check acts for a user by
forwarding the user's credential: a signed-in user's token in
`PolicyEngine-User-Authorization: Bearer <token>`, or a signed-out browser's
`PolicyEngine-Unauthenticated-User`. The user routes authenticate that user
with the same code as a direct request's credential
(`fastapi_routes.v2.user_auth_support`), including `POST /v2/me/upgrade`.
Two differences, both still refusals, because a forwarded token is not
checked before routing:

- an expired or invalid one gets the user routes' own 401 with
  `WWW-Authenticate: Bearer error="invalid_token"` and "The bearer access
  token is invalid", where a direct one now gets the plain 401 above; two
  forwarded headers get that `invalid_token` 401 too;
- a machine-to-machine token from the users' tenant gets 403 whatever
  permissions it holds, where a direct one gets 401; a forwarded token from
  API v1's own tenant is no user token, so it gets the `invalid_token` 401.
`PolicyEngine-User-Authorization` is read only from a server; on any other
request it is ignored. It is not in the OpenAPI schema, because only servers
send it.

With `PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=1`, the same check, before route
matching, also refuses every request that has no server credential, a
signed-in user's own token included, with that 401. `/` and unknown paths are
refused too; a server gets the normal 404 for an unknown path. Only
`GET`/`HEAD /health`, `GET /v2/openapi.json` and CORS preflights (`OPTIONS`
with `Origin` and `Access-Control-Request-Method`) answer without a
credential, matched exactly on the decoded path. They are exempted in the
Public API's own code, because Cloud Run's startup probe calls `/health` on
the container directly. A malformed value, or `1` without
`PUBLIC_API_SERVER_AUTH_ISSUER`, fails readiness and the deploy validation; a
revision that has one anyway answers 503 to every non-public request that is
not from a server. With a malformed value it still serves servers; without
the server issuer there are none.

The deploy's own tests of each candidate send the CI server credential, so
they pass with enforcement on or off. Each push.yml job that calls a deployed
Public API (the staging integration tests, the live simulation tests and the
production smoke tests) requests one Auth0 client-credentials token with
`.github/scripts/request_ci_server_token.sh`, from the CI client of its own
GitHub environment, and passes it to its test step as
`CI_SERVER_ACCESS_TOKEN`. The tests send it in `Authorization: Bearer` on
every request (`tests/integration/deployed_api_credentials.py`), and forward
the signed-in test user's token in `PolicyEngine-User-Authorization`. Only
two kinds of request send no credential: the health polling, on a public
route, and the user-route refusal checks, which also run without any
credential on purpose (the `uncredentialed_api_client` fixture). The CI
client's settings are in both the `staging` and `production` environments:

| Setting | Kind |
| --- | --- |
| `CI_SERVER_AUTH0_DOMAIN` | variable; the tenant's host, whose issuer `https://<host>/` must equal the environment's `PUBLIC_API_SERVER_AUTH_ISSUER` |
| `CI_SERVER_AUTH0_CLIENT_ID` | variable; the client's grant for API v1 in that tenant holds `internal_api:access` |
| `CI_SERVER_AUTH0_CLIENT_SECRET` | secret |
| `CI_SERVER_AUTH0_AUDIENCE` | variable; equals the environment's `PUBLIC_API_AUTH_AUDIENCE` |

Before it requests a token, the script checks that the tenant and audience
are the environment's own, so one environment's token never reaches the other
environment's candidate. After Auth0 answers, it masks the token and checks
that its `scope` holds `internal_api:access`, so a grant without the
permission stops the job at that step, before any test gets 401; in the two
deploy jobs that is before a candidate is deployed. A
missing setting fails the job; so does a test run without
`CI_SERVER_ACCESS_TOKEN`, rather than skipping.

The staging deploy gate (`tests/integration/test_live_v2_policies.py`) also
needs the following in the GitHub `staging` environment:

| Setting | Kind |
| --- | --- |
| `STAGING_AUTH0_TEST_DOMAIN` | variable; its tokens' `iss` must equal staging `PUBLIC_API_AUTH_ISSUER` |
| `STAGING_AUTH0_TEST_AUDIENCE` | variable; equals staging `PUBLIC_API_AUTH_AUDIENCE` |
| `STAGING_AUTH0_TEST_CLIENT_ID`, `STAGING_AUTH0_TEST_CLIENT_SECRET` | secrets; staging-only CI application with the password grant |
| `STAGING_AUTH0_TEST_USERNAME`, `STAGING_AUTH0_TEST_PASSWORD` | secrets; dedicated test user |
| `STAGING_AUTH0_TEST_REALM` | optional variable; database connection for the password-realm grant |

The live test deletes the test user's PolicyEngine account at the start and the
end of each signed-in check. Its signed-out check saves work as fresh random
browser UUIDs, converts one into the test user's account and merges another
into it, and deletes everything it created, so it can run repeatedly. With
Management API deletion configured, deleting the account would also delete
the CI user from Auth0, so the staging deploy job never receives the
`AUTH0_MANAGEMENT_*` settings and the deploy validation rejects them outside
production. The `AUTH0_USER_PROFILES_*` client only reads users, so staging
may have it.

## Auth0 prerequisites (operator)

Configure staging's users' tenant (`policyengine-dev`) first, then
production's (`policyengine`).
[Auth0 tenants and tokens](cloud-run-operations.md#auth0-tenants-and-tokens)
lists every tenant and the tokens it issues.

1. **Custom domain, production only** (`auth.policyengine.org`). Tokens
   requested through it carry that issuer. Finish this before setting
   production's `PUBLIC_API_AUTH_ISSUER`, which must not change once a user
   has signed in (see "Settings"). Staging uses its tenant's own domain.
2. **Public API resource server** (RS256), whose identifier becomes
   `PUBLIC_API_AUTH_AUDIENCE`.
3. **Social connections and SPA applications** for app v3.
4. **Staging-only CI application** with the password grant, plus a test user.
5. **Optional Management API M2M client** with `delete:users`, production
   only. Store its client secret in Secret Manager, put the version's resource
   name in the `production` GitHub secret
   `AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE`, and grant the Cloud Run runtime
   service account (the `GCP_CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT` GitHub secret)
   `roles/secretmanager.secretAccessor` on that secret:

   ```bash
   gcloud secrets add-iam-policy-binding <secret-name> \
     --project=<project> \
     --member="serviceAccount:<runtime-service-account>" \
     --role="roles/secretmanager.secretAccessor"
   ```

   Without the grant, every signed-in account deletion returns 503 and
   deletes nothing.
6. **Optional read-only Management API M2M client** with only `read:users`,
   in each environment's users' tenant (staging and production), for the
   admin routes' emails and names. Put its domain and client ID in that
   GitHub environment's `AUTH0_USER_PROFILES_DOMAIN` and
   `AUTH0_USER_PROFILES_CLIENT_ID` variables, store its client secret in
   Secret Manager, put the version's resource name in the environment's
   `AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE` secret, and grant that
   environment's Cloud Run runtime service account
   (`policyengine-api-cr-staging@policyengine-api.iam.gserviceaccount.com`
   in staging, the `GCP_CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT` GitHub secret in
   production) `roles/secretmanager.secretAccessor` on that secret, with the
   command above. Without the grant, or without `read:users`, admins see
   stored values and an email search answers 503.

## Postmark prerequisites (operator)

For each environment, staging first (C3 · 14):

1. **A Postmark server** with a verified sender signature or domain for the
   sender address (DKIM and Return-Path records in the sending domain's DNS).
   Postmark may review a new account before it sends to outside addresses.
2. **Two templates**, with the aliases `user-invitation` and
   `user-type-changed`, filled from the template data under "Sending through
   Postmark"; create them on the staging server and copy them to the
   production server with Postmark's template copying.
3. **The server token** in Secret Manager, its version's resource name in
   the environment's `POSTMARK_SERVER_TOKEN_SECRET_RESOURCE` GitHub secret,
   and `roles/secretmanager.secretAccessor` on that secret for the
   environment's Cloud Run runtime service account, with the command above.
   Without the grant every email fails with `secret_unavailable`.
4. **`POSTMARK_SENDER_ADDRESS` and `POLICYENGINE_APP_URL`**, GitHub variables
   of the environment. They take effect at the next deploy.

## Rollout

1. Create the GitHub variables and secrets above. Every deploy now requires
   `PUBLIC_API_AUTH_REQUIRED`. Staging deploys also need the test-user settings,
   because the live test is a deploy gate.
2. Run the qualification command read-only against staging and production.
3. Merge. The release migration applies `fbb7488ebe8a` after the seed
   workflow's qualification step passes.
4. Staging: `PUBLIC_API_AUTH_REQUIRED=1` with the staging issuer and audience.
   The staging candidate must pass the signed-in and signed-out live tests
   before promotion.
5. Production: signed-out saving works as soon as the revision serves
   traffic. Set the production Auth0 values once production Auth0, including
   its custom domain, is ready; the issuer cannot change after the first
   sign-in (see "Settings"). The candidate smoke test checks that `/v2/me` and
   `/v2/user-*` requests without a credential, or with a malformed
   unauthenticated-user header, return 401. After promotion, also check that
   `curl https://api.policyengine.org/v2/user-policies?country_id=us`
   returns 401.
6. Apply the proposed Cloud Armor write throttle in preview
   (`docs/migration/armor/proposed/20261012-pol-api-lb-stage-12a-user-writes.yaml`)
   and enforce it only after the runbook's checks. It is the only bound on how
   fast one client can create unauthenticated users.
7. Keep the rollback guard
   (`docs/migration/armor/proposed/20261013-pol-api-lb-stage-12a-rollback-guard.yaml`)
   ready. From the first user-owned record on, signed in or not, it is a
   precondition for any application rollback to a pre-Stage 12A revision (see
   "Rollback").

User-owned routes must never become less restrictive during a cutover. The
migration-contract guard rejects any `/v2/me` or `/v2/user-` contract that
requires neither `Authorization` nor `PolicyEngine-Unauthenticated-User`, and
the registry records each user-owned request once per credential that can make
it.

## Verification

```bash
uv run --frozen --extra dev mypy
uv run pytest tests/unit/v2 tests/unit/libs tests/unit/test_readiness.py \
  tests/unit/test_query_parameters.py tests/unit/test_cloud_run_deploy_scripts.py \
  tests/unit/test_migration_contract_artifacts.py tests/contract -q
V2_ALEMBIC_DISPOSABLE_TEST=1 \
V2_MIGRATION_DATABASE_URL="postgresql+psycopg://.../policyengine_v2_alembic_test" \
  uv run pytest tests/integration/test_alembic_v2_lifecycle.py \
  tests/integration/test_v2_user_identity_persistence.py \
  tests/integration/test_v2_user_type_persistence.py -q
python scripts/export_migration_contracts.py
python scripts/run_quality_guards.py
```

The disposable-Postgres suite proves the following:

- concurrent first sign-ins create one user;
- concurrent first writes by one signed-out browser create one
  unauthenticated user, with every other user column NULL;
- concurrent upgrades of one browser convert exactly once;
- two browsers upgrading into a new account at once share it: one converts,
  the other merges;
- a merge moves every association kind, saved dynamics included, with their
  IDs, keeps report links valid, and deletes the unauthenticated user;
- a signed-out write waits for a conversion and then gets 401, or, after a
  merge, starts a new unauthenticated user;
- a signed-out account deletion racing a conversion never deletes the
  converted user;
- named `ON CONFLICT` targets work;
- `MATCH SIMPLE` composite keys accept NULL v2 references;
- account deletion cascades after removing legacy mappings;
- the runtime role deletes another user's account for an admin;
- an admin's deletion of their own account waits for a concurrent demotion
  of the other admin and is then refused as the last admin's;
- two admins deleting each other at once leave one admin;
- NaN and Infinity never reach JSONB;
- the parent revision's table usage works against the Stage 12A schema (see
  "Schema compatibility");
- the qualification transaction is read-only.

## Deferred

- A later autogenerated revision that drops the retired `country` and `label`
  columns from `user_simulation_associations` and `user_report_associations`,
  once no deployable Public API revision maps them.
- A retention policy for unauthenticated users whose browsers never return.
  Nothing expires them today.
- An explicit claim flow for legacy-app users (`POST /v2/me/legacy-claims`).
- Saved simulations and reports have accepted detailed-save `simulation_id` and
  `report_id` since C1 · 8; see "Saved detailed-save simulations and reports".
