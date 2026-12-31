# Stage 9 v2 metadata deployment runbook

This runbook intentionally omits database hosts, database URLs, passwords,
project references, environment names, secret-resource names, service-account
identities, and physical dataset locations. Resolve those values from the
approved environment inventory and secret-management system.

## Scope

Stage 9 populates the dormant v2 US and UK reference catalogs and exposes
read-only, resource-specific routes from the Cloud Run ASGI application under
`/v2`. The routes separately serve tax-benefit models, model versions,
variables, parameters, direct parameter-tree children, canonical parameter
values, dynamic parameters and their values and tree (see "Dynamic parameter
routes"), logical input datasets, regions, and compact economy-selection
options. Collection routes require `country_id`, use bounded `offset` and
`limit` pagination, and never assemble the complete catalog into one response.
The generated OpenAPI document is available at `GET /v2/openapi.json`.

The unprefixed Flask/API v1 routes remain mounted within the Cloud Run ASGI
application and do not expose these resources. Stage 9 does not change
`GET /us/metadata`, `GET /uk/metadata`, their callers, or their v1 data source.
Existing clients must not be redirected to the v2 resource routes.

The initializer creates only reusable logical input `Dataset` rows. Each row
has `is_output_dataset=false` and a null `storage_path`. It creates no
package-derived `DatasetVersion` rows or simulation/report output datasets and
does not modify `Simulation`, `Report`, or `ReportRun` rows or their dataset
references.

## Loading a catalog version on demand

`GET /v2/model-catalog?country_id=<us|uk>[&policyengine_version=<version>]`
returns only the small parts of one catalog version: the model and model
version (with the current-law policy id and the years offered), the entities
(`key`, `plural`, `is_person`), the basic inputs, every region and logical
input dataset, and the economy choices. A catalog without regions, such as a
household-only country's, has empty region, dataset and economy-choice lists
rather than an error. A version published before catalog format 2 has a null
`catalog_format` and empty entities and basic inputs. `spm` says whether the
version offers SPM settings for a household: `available`, and when it does,
`settings_schema` (the JSON schema of a household's `spm` selection) and
`defaults` (the certified selection for every field a household leaves out).
Catalog publication records it for each US version from the simulation
service's public `GET /versions`, after publishing the version. Any other
country, and a bundle without a certified capability, has `available` false;
a version whose availability no publication has recorded yet (the simulation
service didn't serve its PolicyEngine.py version, or its versions couldn't be
read) has `available` null, unknown. The result names the
selected PolicyEngine.py version, so a client that starts without a version
learns the running one and requests every other part for that exact version.
The query uses the shared `CatalogQuery` model: unknown and repeated
parameters are rejected.

`GET /v2/model-catalog/variables` (same query) returns every variable of the
version in name order, in one response, with the catalog format 2 fields:
`is_input_variable`, `hidden_input`, `module_name`, `adds_parameter_path`,
`subtracts_parameter_path`, `enum_values` (each value's name and its label,
in the type the country package declares), `unit` (for example
`currency-USD`) and `definition_period` (`year`, `month` or `eternity`), which
the household builder and breakdown read (currency formatting, per-period
labels and household validation). Where a variable's `adds` or `subtracts` list
comes from a parameter, `part_parameter_values` maps that
parameter's path to its current-law values in start-date order
(`start_date`, `end_date`, `value`), so a client picks the list for the year
it shows instead of the list resolved on 2025-01-01; a path whose parameter
the version lacks maps to an empty list. `GET /v2/variables` pages carry the
same variable fields.

`GET /v2/model-catalog/parameters` takes the same query plus one or more
`name` keys (at most 100, each an exact parameter path) and returns those
parameters in name order, each with its `economy` and `household` flags and its
current-law values in start-date order, in one response: a client showing or
editing a reform loads all of its parameters at once. `node_labels` maps each
ancestor of a returned parameter that the version stores as a parameter node
to its stored label (null when it has none), for breadcrumbs; a bracket index
such as `rates[0]` counts as a child of its schedule `rates`. `missing_names`
lists requested names the version has no parameter for, so a reform saved
against an older version still opens. `GET /v2/parameters` pages and details
carry the same `economy` and `household` flags.

Every answer that describes a policy parameter also carries `period`, the
period its value covers, in the country package's words (`month`, `year`,
`day` and others; any text is possible): `GET /v2/parameters` pages and
details, `GET /v2/parameters/children` and `GET /v2/model-catalog/parameters`.
It is null when the package states none, and for every parameter of a version
published from a PolicyEngine.py release whose parameters have no `period`.

`GET /v2/parameters` also accepts repeated `name` keys (at most 100) to page
only those exact parameters, and `GET /v2/parameter-values` repeated
`parameter_name` keys to page only those parameters' values.

Every v2 metadata route reads its query through the shared query models in
`policyengine_api.query_parameters` (`CatalogQuery`, `CatalogPageQuery` and the
resource-specific models built on them): unknown parameters, repeated scalar
parameters, a missing or unsupported `country_id`, a malformed
`policyengine_version` and out-of-range `offset` or `limit` values are
rejected with HTTP 422 before any read. Before, the routes other than the
`/v2/model-catalog` ones ignored unknown parameters, and an unsupported country
or malformed version returned HTTP 400 from the read. A country given in the
path (`/v2/tax-benefit-models/by-country/{country_id}`) that is not supported
still returns HTTP 400.

## Database round trips per request

Metadata reads use sessions on the shared v2 pool
(`get_v2_read_session_factory`), which only the metadata reader opens. They
run in a transaction because the limit on a statement's time, five seconds,
holds only inside one (see "Connections to API v2's database" in
[`cloud-run-operations.md`](cloud-run-operations.md)). Each read is one
statement on a published catalog version's rows. After
publication, the version's own row changes only in its time-period options,
in `catalog_last_published_at`, which each publication of the version sets,
and in `catalog_values_pruned_at`, which catalog pruning sets and restoration
clears; its other rows change only when pruning deletes its current-law
values, tree rows and search file, which restoration writes back identically
(see "Catalog pruning"). A read that finds none of those rows reads the
version's `catalog_values_pruned_at` again, so the reads need no common
snapshot. The sessions refuse to flush added
or changed rows (`ReadOnlySessionError`); a statement passed directly to
`execute` is not checked, so the metadata connectors keep to `SELECT`. Each process also keeps every catalog version a request has
selected (`SelectedCatalogStore`), since a published version's row changes
only in the ways just listed: a release's publication replaces its
time-period options before that release's processes start (see "Time-period
options"), sets its `catalog_last_published_at`, which no read uses, and
pruning or restoration sets or clears its `catalog_values_pruned_at`. Later
requests for the same country and version therefore skip the selection query;
failed selections are not kept. A kept selection's
`catalog_values_pruned_at` can be out of date, so the reads of the rows
pruning deletes check it again (see "Catalog pruning"). By statement logging in a local
database, a session with one read sends five statements once the process has
selected that version: the pool's liveness check (`pool_pre_ping`), `BEGIN`,
the limit on a statement's time, the read and `ROLLBACK`. Each further read,
such as the second of `/v2/model-catalog` (regions and datasets), adds one
statement. While the sessions ran in autocommit mode, they sent only the
liveness check and the reads.

## Response caching

Every successful metadata response carries a strong `ETag`, a hash of its
exact body, and `Cache-Control: public`. A request that names its catalog with
`policyengine_version` may be reused for a day (`max-age=86400`): of what a
response serves, a published catalog version changes only when a release
replaces its time-period options (see "Time-period options"); no response
serves `catalog_last_published_at` or `catalog_values_pruned_at`. Such a
response therefore changes only then, with the
route's response format or with the day it is read on, and the `ETag` lets a
client revalidate after the day. Catalog pruning doesn't change a successful
response: it deletes rows, which restoring writes back identically, and a
pruned version's 404, or 503 for the running version, carries
`Cache-Control: no-store` (see "Catalog pruning"). A request without it selects the running
version, which changes on deploy, and may be reused for five minutes
(`max-age=300`). A response that depends on the request's UTC day, which is
`GET /v2/parameter-values?current=true` and
`GET /v2/dynamic-parameter-values?current=true` (the values in effect today), take
the request's instant once: the read selects that day's values, and the
response may be reused only until the UTC midnight after that instant,
whichever lifetime would otherwise apply (`max-age=0` if its headers are
written after that midnight). A request whose `If-None-Match` names the current `ETag` (strong or
weak form, alone or in a list) gets HTTP 304 with no body. Error responses
carry neither header; a pruned version's 404, or 503 for the running version,
carries `Cache-Control: no-store` instead. Every cacheable response, and every 304, carries
`Vary: Origin, Accept-Encoding`, each value once: the API reflects every
origin in `Access-Control-Allow-Origin` and a request without `Origin` gets no
such header, so a shared cache must keep responses apart by `Origin`, and gzip
compresses bodies for clients that accept it. A 304 carries the same `Vary` as
its 200. The CORS and gzip middleware append to `Vary` without checking for
values already present, so the application's outermost middleware
(`UniqueVaryMiddleware`) lists each value once. `ETag` is
listed in `Access-Control-Expose-Headers`, so
browser scripts on other origins can read it (`Cache-Control` is readable
without that).

Each API process also keeps the serialized bodies of `/v2/model-catalog` and
`/v2/model-catalog/variables` once built, each with its `ETag` computed once,
for up to eight route, country and version combinations (least recently used
dropped first; the 6.10.0 US variables body is 4,190,824 bytes uncompressed,
so eight entries hold about 12 MB for both countries' two routes at two
versions). A response is kept under the exact version it was read from,
so a request without `policyengine_version` (the process's running version,
which never changes while it runs) and one naming that version share it. A
version's SPM availability is the one part recorded after publication: a
process that built a version's `/v2/model-catalog` body before publication
recorded it keeps reporting its availability as unknown until it restarts, normally at the
deployment that follows the publication run. Only
the first successful request per process reads the database. Requests that
arrive while that read is in progress wait for it and all receive its outcome,
the kept response or a copy of its error response, so one failing read is not
repeated by each of them; a failed read is not kept, so the first request after
it reads again. Measured locally against the full 6.10.0 US catalog, the
variables route takes about 160 ms when read and about 25 ms when kept, most of
it compression.

## Configuration and credential boundaries

Select the target with `V2_SUPABASE_PROJECT_REF` and
`V2_SUPABASE_ENVIRONMENT`. Confirm both values against the approved inventory
before connecting.

Use three separately managed database credentials:

| Operation | Configuration | Required database access |
| --- | --- | --- |
| Alembic schema upgrade | `V2_MIGRATION_DATABASE_URL` | Reviewed v2 schema changes; no application-runtime use |
| Catalog publication | `V2_DATA_WRITE_DATABASE_URL` | Row insertion, update, selection, deletion from `parameter_values`, `dynamic_parameter_values`, `parameter_tree_children` and `parameter_search_files` (catalog pruning), `ANALYZE` of the catalog tables (`MAINTAIN`, which also allows `VACUUM`, `CLUSTER`, `REINDEX` and `LOCK TABLE` on them), temporary tables, and transaction-scoped advisory locks; no persistent schema changes |
| Preview GET requests | `V2_RUNTIME_DATABASE_URL` or `V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE` | Catalog selection only during Stage 9; no migration access |

Do not place more than one database URL in the environment of either the
migration or publication process. Cloud Run API processes receive only the
runtime Secret Manager resource identifier. They resolve the URL lazily when a
v2 preview request is made; application startup and unprefixed v1 requests do
not resolve it.

Give the Cloud Run runtime identity access only to its approved runtime URL
secret. Do not give an application runtime identity access to the migration or
catalog-publication credentials.

## Pre-activation sequence

The release workflow calls `.github/workflows/seed-v2-database.yml` for
the selected GitHub Environment before creating an API candidate. Its steps
must execute in this order:

1. Install the locked application dependencies from the same revision that
   will be deployed.
2. Supply only `V2_MIGRATION_DATABASE_URL` and the target identity, then run
   `.github/scripts/migrate_v2_metadata_schema.sh`. This upgrades the v2
   Alembic chain, confirms all heads are current, and detects ungenerated model
   changes.
3. Remove the migration URL from the command environment.
4. Supply only `V2_DATA_WRITE_DATABASE_URL`, the same target identity,
   `HUGGING_FACE_TOKEN` (from the organization secret
   `PE_UK_PRIVATE_HF_READ_TOKEN`) and `SIMULATION_ENTRYPOINT_URL` (the
   environment's secret, the same simulation service the candidate calls),
   then run `uv run python scripts/publish_v2_metadata_catalog.py`. It stops
   before reading anything if `SIMULATION_ENTRYPOINT_URL` is unset. Before
   publishing a catalog version that is not stored yet, the command reads the
   certified data artifacts its regions' filters use and stops if one cannot
   select a region. It stops before reading anything if a UK version needs
   checking and `HUGGING_FACE_TOKEN` is unset, because the UK data repository
   is private. After publishing, it records each version's SPM availability
   from the simulation service's public `GET /versions`; when that can't be
   read, the command still succeeds, its evidence's `spm_availability` lists
   the versions not recorded with the reason, and it prints the reason to
   stderr.
5. Require the command to finish successfully and retain its non-secret JSON
   evidence before creating the candidate revision.
6. Deploy the Cloud Run candidate with the target identity and
   `V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE`. Keep all existing route selectors
   and traffic rules unchanged.

Any schema-upgrade, revision-check, extraction, compatibility, publication, or
post-publication validation failure stops the workflow before candidate
creation. The currently serving revision remains unchanged.

Step 4 also prunes older catalog versions once the publication has committed
(see "Catalog pruning"), while the previous revision still serves traffic.
From the second release that includes pruning on, that revision reads
`catalog_values_pruned_at` and answers 404 with `Cache-Control: no-store` for
a pruned version. Code from before issue #4243 answered 503, so during the
release that brings the 404, its previous revision still answers 503. The
previous revision of the first release that includes pruning doesn't read the
column. From
that release's seed job until its promotion, and until the next successful
release if promotion fails, it answers a request that names a pruned version
in `policyengine_version` with:

- a 200 holding no current-law values from `/v2/parameter-values`, and
  parameters or variables without their values from
  `/v2/model-catalog/parameters` and `/v2/model-catalog/variables`, each with
  `Cache-Control: public, max-age=86400` and an `ETag`, so a client or shared
  cache can keep that empty answer for a day;
- a 503 from `/v2/parameters/children` and `/v2/parameters/search-file`, as
  for a version without a tree or search file, and a 404 from
  `/v2/parameter-values/{value_id}`.

Requests without `policyengine_version` read the running version, which is
kept, and are not affected. The maintainers accepted this window for that one
release, as an exception to the rule that the serving revision works with the
database changed on its own (`docs/engineering/skills/alembic-migrations.md`),
because nothing in production calls these routes with an older version until
the v3 switch.

Initialization is an explicit deployment operation, once per target and
deployment artifact. It must never be called by a module import, an individual
web or worker process startup, a readiness check, an HTTP request, or an
ordinary process restart. The release workflow may repeat the explicit command
because publication is serialized and idempotent.

## Source and regional dataset behavior

The command obtains the US and UK models and packaged dependency selections
through PolicyEngine.py. `TaxBenefitModelVersion.version` stores the canonical
PolicyEngine.py version once. Variables, parameter nodes, parameters, logical
datasets, and regions reference that model-version row; parameter values obtain
the version through their parameter. Model descriptions, current-law IDs, and
metadata time-period options are stored on the model-version snapshot.
PolicyEngine Core and country-package versions are derived diagnostic evidence
and are not separately persisted.

Catalog format 2 adds the metadata the app's v3 workspace reads, taken only
from PolicyEngine.py's public records, which carry it from the release that
publishes entities, basic inputs and these flags:

| Record | Fields |
| --- | --- |
| Model version | `catalog_format` (2), `entities` (`key`, `plural`, `is_person`, in the package's order), `basic_inputs` (the household builder's default fields) |
| Variable | `is_input_variable`, `hidden_input`, `module_name`, `adds_parameter_path` and `subtracts_parameter_path` (the parameter whose dated value lists the variables summed; `adds` and `subtracts` keep the list PolicyEngine.py resolved), `enum_values` (`value` and declared `label`, in order), `unit` (for example `currency-USD`) and `definition_period` (`year`, `month` or `eternity`), which the household builder and breakdown read |
| Parameter | `economy`, `household` |

Publication also stores a policy parameter's `period` where PolicyEngine.py
publishes one. It is optional, so a release without it publishes as before,
with null periods; a period that is not text stops extraction. Each later
publication of a stored version compares its periods with the installed
package's, as it does every other field.

Bracket schedules are parameter nodes with their stored label, or none when the
package stores none. An empty basic-input list is stored as empty. Extraction
stops before reading any record if the installed PolicyEngine.py does not
publish these fields, and names each missing field: 6.7.5 and 6.11.1
publish only the variables' unit and definition period. It also stops if the
model has other than one person entity, names a basic input or a parameter path
that is not published, gives enum labels that do not match the variable's
possible values or are not JSON scalars, or gives a flag that is not a boolean.
An opt-in test, `tests/integration/test_v2_catalog_metadata_parity.py`,
compares every format 2 field for the US and the UK with what
`/{country}/metadata` builds. CI does not run it, because it extracts every
variable and parameter of the installed models, with their values, and builds
each country's v1 metadata; set `RUN_V2_CATALOG_METADATA_PARITY=1` to run it.

Publication never fills in a stored version's format 2 fields. A version
published before format 2 has a null `catalog_format` and null format 2
fields, and later publications of the same PolicyEngine.py version compare it
without those fields. The first PolicyEngine.py version published after format 2 deploys
carries them.

Parameter extraction requires the PolicyEngine.py public history contract from
5.0.4 and later: values are ordered from oldest to newest, bounded `end_date`
values are inclusive and fall one day before the following `start_date`, and
the newest value is open-ended. The initializer validates that contract and
does not reorder, deduplicate, or repair package output. A value superseded on
the immediately following day therefore has equal start and end dates and is a
valid one-day interval.

Regions come from the Public API's checked-in reference files, one per country
(`policyengine_api/data/v2/catalog/region_reference_files/`), not from
PolicyEngine.py's region registry. Each row lists a region's code, label, type,
parent, US state, the value that selects its households, and the v1 identifier
it replaces. Each country's default dataset is the one the installed
PolicyEngine.py release names in its manifest (`default_dataset`); the Public
API sets none of its own. Publication stops if the manifest names no default,
if the release does not certify it, or if the release routes national regions
to another dataset. A scoping rule per country and region type gives each
region its dataset from the certified data release and its filter:

| Regions | Dataset | Filter |
| --- | --- | --- |
| US national | the release's default dataset (`populace_us_2024` in 6.11.1) | none |
| US states and congressional districts | the release's state and district dataset | `row_filter` on `state_fips` or `congressional_district_geoid` |
| UK national | the release's default dataset (`microcosm_uk_2024_25` in 6.11.1) | none |
| UK nations | the release's default dataset | `row_filter` on `region` |
| UK constituencies and local authorities | the release's local-area dataset (`microcosm_uk_2024_25_dense` in 6.11.1), which carries their codes | `row_filter` on `constituency_code_oa` or `la_code_oa`, value the ONS code |

If the release names no dataset for a US state or district, those regions use
the default dataset and the command emits one summary warning with the affected
region types and counts. A UK constituency or local authority cannot fall back,
since the national file has no area codes: a release that routes no dataset to
their type stops publication. Region types without a rule, such as US places
until the data can select them, are left out and counted in the evidence's
`omitted_region_summaries`.

Before a new catalog version is published, the command reads the HDF5 metadata
of each dataset the row filters use, with ranged requests at the pinned
revision, and stops if a filter's column is missing from its dataset's
household columns. It does not check that a column holds rows for every
region's value.

Review the fallback and omitted-region summaries on every new PolicyEngine.py
release. A changed count may identify an upstream change to the release's
datasets even when publication otherwise succeeds.

A catalog version is identified by its country and PolicyEngine.py version.
Once published, its rows change only in its time-period options (see
"Time-period options" below), in `catalog_last_published_at`, which each
publication of the version sets, and when catalog pruning deletes its
current-law parameter values, parameter tree and search file and sets
`catalog_values_pruned_at`, which publishing the version again restores
identically from the same packages and clears (see "Catalog pruning"
below). When the command republishes a stored version
whose staged regions differ from the stored ones, it keeps the stored regions
unchanged, prints a warning with the country, the version and the counts of
staged region rows the stored version lacks and of stored rows not staged, and
continues. Its evidence then describes what is stored: the region count is the
stored one, `kept_regions` lists the country, version, stored and staged region
counts, and the fallback and omitted-region summaries leave that country out,
since they describe staged regions that were not published. Every other table
must still match exactly. Region reference changes therefore take effect in the
next catalog version that is published.

### Time-period options

A catalog version's time-period options (`metadata_time_periods`), the years
`/v2/economy-options` offers for it, come from the Public API's code, not from
PolicyEngine.py: each country's years are defined once in
`policyengine_api/economy_years.py`, which `/{country}/metadata` offers in
`economy_options.time_period` and the economy routes accept (US 2024 to 2036,
newest first; UK 2024 to 2032, oldest first). They can therefore change while
the PolicyEngine.py version stays the same, so republication does not compare
them. After every other table and column of a stored version has been
compared, publication replaces its time-period options with the staged ones
in the same transaction when the two lists differ, order included. It prints a
warning with the country, the version and the previous and new years, and the
evidence's `updated_time_periods` lists the same. Publication stages only the
installed PolicyEngine.py version, so other stored versions keep the years
they were published with.

A release publishes its catalog before its own processes start. Processes of
the previous release keep the years they already read until they stop, and an
HTTP cache can keep a response with the previous years until it expires (five
minutes, or a day for a request naming `policyengine_version`).

### Dynamic parameters

Since revision `7f7335f0eb31` (C1 · 50), publication stores a version's model
assumptions, the parameters a dynamic may set
(`policyengine_api/dynamic_parameters.py`: `gov.simulation.`, US `simulation.`
and UK `gov.dynamic.`), in `dynamic_parameters`, and their current-law values
in `dynamic_parameter_values`, with the same catalog IDs as before. Every other
parameter stays in `parameters`, so the policy routes (`/v2/parameters`,
`/v2/parameter-values`, `/v2/model-catalog/parameters`), the parameter tree
and the search file no longer list them. Publication compares, restores and
prunes both tables as it does `parameters` and `parameter_values`, and the
evidence counts them apart (`entity_counts`' `dynamic_parameters` and
`dynamic_parameter_values`). The revision moved every stored version's rows;
`docs/engineering/skills/alembic-migrations.md` ("API v2 dynamic parameters in
their own tables") describes it and its deploy order. C1 · 51 adds the routes
that serve them.

### Dynamic parameter routes

Six read-only routes serve dynamic parameters apart from policy parameters
(C1 · 51; the user's decision in C1 · 46, Q4). They read dynamic parameters
and values only from `dynamic_parameters` and the rows of
`dynamic_parameter_values` that no dynamic owns. The children route and
`/v2/model-catalog/dynamic-parameters` also read the shared
`parameter_nodes`' labels and descriptions, and the children route the
`enum_values` of `variables`. The routes take their queries from the shared
query models and answer as their policy counterparts do:

| Route | Query | Policy counterpart |
| --- | --- | --- |
| `GET /v2/dynamic-parameters` | `ParameterCollectionQuery`: page, `search`, repeated `name` | `/v2/parameters` |
| `GET /v2/dynamic-parameters/{parameter_id}` | `CatalogQuery` | `/v2/parameters/{parameter_id}` |
| `GET /v2/dynamic-parameters/children` | `DynamicParameterChildrenQuery`: page, `parent_path`, `settable` | `/v2/parameters/children` |
| `GET /v2/dynamic-parameter-values` | `ParameterValueCollectionQuery`: page, `parameter_id`, repeated `parameter_name`, `current` | `/v2/parameter-values` |
| `GET /v2/dynamic-parameter-values/{value_id}` | `CatalogQuery` | `/v2/parameter-values/{value_id}` |
| `GET /v2/model-catalog/dynamic-parameters` | `CatalogQuery` | `/v2/model-catalog/parameters`, without names |

- **Items** are the policy routes' items: a parameter's summary (`id`,
  `name`, `label`, `description`, `data_type`, `unit`, `period`, `economy`,
  `household`) and a value's (`id`, `parameter_id`, `value`, `start_date`,
  `end_date`). `parameter_id` is the dynamic parameter's catalog ID, which
  `POST /v2/dynamics` takes. `period` is always null here, as the catalog
  stores none for a dynamic parameter.
- **IDs outside the category** answer 404: a policy parameter's or policy
  value's ID, a value a dynamic sets, and another version's ID. The policy
  routes answer 404 for a dynamic parameter's IDs.
- **Which dynamic parameters a dynamic may set** (C1 · 46, Q5): one whose
  `economy` or `household` flag is true (`is_dynamic_settable`, beside
  `is_reform_changeable` in `parameter_tree.py`). The rule names no path, so
  the US top-level `simulation.*` parameters qualify. At policyengine-us 2.2.2
  and policyengine-uk 2.174.1 it admits all 29 US and 78 UK dynamic
  parameters. A version stored before catalog format 2 has null flags, so it
  admits none. No route carries a field for it: a client reads the two flags.
  Only the children route filters by it, with `settable=true`. `POST
  /v2/dynamics` accepts any dynamic parameter of the version.
- **`/v2/model-catalog/dynamic-parameters`** returns the version's whole
  category in one response, for v3. It lists every dynamic parameter in name
  order with its current-law values by date (`start_date`, `end_date`,
  `value`), plus `node_labels`: each stored ancestor node's stored label, null
  when it has none. `node_descriptions` has the same keys, each with the
  node's stored description, null when the country package gives none. Each
  request makes three indexed reads of under 300 rows. No process keeps the
  body (see "Response caching").
- **`/v2/dynamic-parameters/children`** builds the tree on each request. It
  reads the version's dynamic parameters, the stored labels and descriptions
  of their ancestor nodes, and the `enum_values` of the version's enum
  variables, then builds the rows with `parameter_tree.build_parameter_tree`,
  so its labels, order and counts of logical parameters follow the policy
  tree's rules (see "Parameter tree"). The enum read
  is the largest: the `enum_values` of 290 variables, about 458 KB of JSON,
  for the US at policyengine-us 2.2.2, and of 42 variables, about 41 KB, for
  the UK. There is no stored tree table and no search file for this category.
  - A node child's `description` is the node's stored description, or null. A
    parameter leaf's is null, because its `parameter` holds it.
  - The top level is `gov`, plus `simulation` for the US. The tree holds only
    the nodes above a dynamic parameter, so a stored node with no dynamic
    parameter below it, such as the UK's `gov.simulation.labor_supply_responses`,
    is left out.
  - Without `settable`, children are in path order, with a schedule's
    brackets in bracket order. With it, only the children a dynamic may set,
    sorted by label, with child counts that count only those.
  - An unknown parent path has no children. Every version has a tree to
    build, so the route never answers the policy tree's 503 for a version
    without one.
- **Pruned versions** (C1 · 46, Q3): the value routes, the children route and
  `/v2/model-catalog/dynamic-parameters` answer a pruned version as the policy
  routes do (see "Catalog pruning"). `/v2/dynamic-parameters` and its detail
  serve parameter rows, which pruning keeps.
- **Deploy order:** the routes read the tables that revision `7f7335f0eb31`
  creates. They merge after C1 · 50, and the seed job applies the revision
  before the release that serves them starts.

### Parameter tree

Publication also writes parameter trees into `parameter_tree_children`, which
`/v2/parameters/children` reads one level at a time. A tree holds policy
parameters only: model assumptions, and the folders that hold only them
(`gov.simulation`, US `simulation`, UK `gov.dynamic`), are not rows of it. A tree is built from a
catalog version's parameter and node records: every node and parameter is one
row under its parent's path, a `[` starts a child as a `.` does (so a bracket schedule is one node
whose children are its brackets, labelled "Bracket 1", "Bracket 2" and so on),
and labels take the form the app's newer interface shows in every view: the
stored label with underscores as spaces and its first letter upper-cased, or,
without one, the last part of the name in that form (so an unlabelled schedule
`...rates.uk` is "Uk"). A label PolicyEngine.py made for a parameter without
one also gets the last part of the name, as v3 shows it today: a bracket field
labelled from its schedule ("Income Tax main rates (bracket 1 rate)" is
"Rate") and a breakdown parameter labelled from its breakdown parent
("Standard deduction (Single)" is "SINGLE"). A breakdown label is recognised
when it is an ancestor's stored label followed by one value per level below
it, each the key, a label the catalog's enum variables give the key, or a
dimension label followed by the key. A label the package writes in one of
those forms is shortened too, such as the UK's "Maximum LHA (category A)",
shown as "A". The catalog's other reads keep the label. Each row also records its position among all its
siblings and, if a reform can change it, among the siblings a reform can
change: a parameter under `gov` whose economy or household flag is set and whose path names
neither `taxsim`, `gov.abolitions` nor `pycache`, and every node above such a
parameter. These are the rules of the tree the app's newer interface builds
from v1 metadata. Trees are written only for versions with catalog format 2,
so every parameter in a tree has both flags.

Each node row also stores `logical_parameter_count`, how many logical
parameters are at or below it, counted as the model explorer
(`policyengine-model`'s `getFolderContents` and `getParameterGroup`) counts
them on a folder's card (E8 · 1a). A parameter belongs to the logical
parameter its name gives without its first `[n]` and everything after it, and
without trailing parts that are all capitals (two or more characters) or all
digits, keeping at least one part: every bracket of a schedule and every case
of a breakdown, such as `gov.usda.snap.max_allotment.main.CONTIGUOUS_US.1`,
belong to one (`gov.usda.snap.max_allotment.main`). A node counts the logical
parameters whose name is its path or below it; one that holds only parts of a
logical parameter above it, such as a bracket or `CONTIGUOUS_US`, counts 1. So
`gov.states.sc.dss.ccap.rates.center.FULL_TIME` counts 3, its own `A`, `B` and
`C`, although it also holds cases of `center`. A parameter whose path contains
`.abolition` isn't counted, as the explorer hides it. The count covers every
parameter of the tree, in both views; a parameter row's is null. The dynamic
parameter tree, built on each request, counts the same way. Each tree counts
only its own parameters: the policy tree leaves out model assumptions and the
dynamic tree holds only them, so `gov`, which both trees have, counts fewer
than the explorer's `gov`, which holds every parameter. A folder counts every
logical parameter of its subtree, whatever group the explorer shows it in:
the explorer's UK view shows Scotland's income tax rates
(`gov.hmrc.income_tax.rates.scotland`) with the devolved governments and
leaves them out of the HMRC folders above them, which count them here
(Anthony, 2026-12-22: the explorer applies its own grouping, E8 · 4).

In the same transaction, the command writes the tree of each version in the
catalog it publishes, which comes from the installed packages, when that
version has none: the versions it publishes now, and the installed version when
an earlier release stored it with catalog format 2 but without a tree. An
installed version stored before catalog format 2 gets none, since its parameter
rows store no flags. The rows are built from the
catalog's own parameter and node records; only the stored parameters' IDs are
read, by name, so the rows reference them, after publication has checked that
the stored rows match the catalog. This is a row-only, idempotent insert of
package-derived rows, which the deployment-seeder passage of the Alembic skill
allows. The evidence's `parameter_trees_written` lists each version written,
with its model, version and row count, and publication fails if a version in
the catalog with catalog format 2 is still without a tree when it finishes.

A tree written before `logical_parameter_count` existed has null counts. When
a version in the catalog has a node row without a count, publication deletes
that version's tree and writes it again from the catalog in the same
transaction, as it writes a missing one, and lists it in
`parameter_trees_written`; it fails if one is still without counts when it
finishes. The catalog writer may insert and delete tree rows but not update
them, and nothing references a tree row's ID. The first release after the
column's revision so fills the counts of the version API v1 runs, in staging
and then in production.

Other stored versions get no tree, and keep a tree without counts as it is.
Writing one for them would derive rows from
what earlier releases stored, a data migration that the Alembic skill's rules
leave to a human migration decision, so it is not done; such a version gets a
tree only if a person decides on that migration. Its folders answer with a
null `logical_parameter_count`.

`/v2/parameters/children` lists one level with one indexed read:
`parent_path` names the node ("" for the top level), and
`reform_changeable=true` keeps only the children a reform can change, sorted
by label, with child counts that count only those. Without it, children are
in path order, with a schedule's brackets in bracket order. A node carries
its child count, its `logical_parameter_count` (the same in both views; null
for a version whose tree was written without counts) and its `description`
from `parameter_nodes` (null when the country package states none), a
parameter its summary, which holds its own description, and a null
`logical_parameter_count`. An unknown parent path has no children. The route reads its query through the shared strict query models,
so unknown or repeated parameters, an unsupported country and a malformed
`policyengine_version` return 422 (the last two returned 400 before). A
catalog version without a tree returns 503 with a message that names the
version.

### Parameter search file

Publication also writes the parameter search file of each catalog version it
publishes into `parameter_search_files`: one gzip-compressed JSON file per
version and file format, with the SHA-256 of the uncompressed JSON. The current
format is 2 (C1 · 50), which leaves model assumptions and their folders out of
every list, as the tree does; format 1 listed them. Versions stored before
keep their format 1 files, which the previous release serves. Publication
writes a format 2 file only for the version it installs, so an older stored
version has none, and the route answers 503 for it, until a release installs
it again. The file holds
what the app's newer interface's parameter search reads:

- every parameter a reform can change (the parameter tree's rule) with its
  path, stored label, unit, description, and whether a draft can edit its
  current-law value: a number, a yes/no value or an infinite threshold. Where
  that changes over time (a bracket that stops applying has a null value from
  that date), `editable` describes the earliest value and `editable_changes`
  lists the dates from which it changes, so the file does not depend on the
  day it was built;
- the path and stored label of every other parameter under `gov`, which the
  search's concept clusters, acronym aliases and member labels read;
- the path and stored label of `gov` and every node under it that has a stored
  label, for breadcrumbs, schedule names and concept clusters.

Labels are stored labels, or null: the search treats a label that only
restates its path's last key as a placeholder, so its reader applies v1's
fallback (the key with underscores as spaces, "bracket N" for a bracket).

The file is built from the installed packages' catalog, never from rows an
earlier release stored, so publication writes one only for the versions it
publishes: each new version, and the installed version when an earlier
release stored it before search files existed. A version that is neither has
no file until a person decides otherwise. An installed version stored before
catalog format 2 (`catalog_format` null) gets none either: it has no stored
economy or household flags, so a file built from the installed catalog's
flags would contradict its own parameter rows. Writing only inserts; a stored file
of the same format must equal the one built from the installed packages, and
publication fails if it differs or if a version it publishes is left without a
file. A later file format adds a row for the version instead of changing the
stored one. The evidence's `parameter_search_files_written` lists each file
written with its model, version and uncompressed and compressed sizes in bytes.

`/v2/parameters/search-file` (query `country_id`, optional
`policyengine_version` and optional `format`) serves the selected version's
file of the current format. `format`, when given, must be the current format,
2, so a client can put the format in the address it caches; any other value
returns 422. A client that accepts gzip receives the stored bytes with
`Content-Encoding: gzip`; any other client receives the uncompressed JSON. The
body is the file itself, not the `status`/`result` envelope. Each
representation has its own strong `ETag`, made from the SHA-256 of the
uncompressed JSON (`"<sha256>"`, or `"<sha256>-gzip"` for the gzip one). The
cache lifetime, `Vary` and the 304 for a matching `If-None-Match` are those of
every metadata route. A version without a file of the current format returns
503.

### Catalog pruning

Each stored catalog version costs about 550 MB per environment, mostly its
current-law parameter values (about 1.2 million rows) and its parameter tree.
Every publication records, in its transaction, when it published each version
it publishes, whether it inserted it, found it unchanged or restored it
(`catalog_last_published_at`). After the publication transaction commits,
publication keeps, for each country's model, the installed version (the one it
published or republished) and the two most recently published other stored
versions, and chooses every other stored version of that model that isn't
pruned already. Versions are ordered by `catalog_last_published_at`, or by
`created_at` for a version no publication has recorded since the column was
added, with ties ordered by `created_at` and then version text.

Two others are kept so that the version the serving revision runs is kept.
The release workflow seeds before it deploys and promotes a release, and puts
the previous revision back when promotion fails. After one failed promotion
the serving version is therefore the second most recently published other
one, and after a rollback to an older version, the rollback's own
publication made that version the most recently published. The rule still
fails in one case: two consecutive releases whose promotions fail, followed by
a third release, can prune the version that is still serving.

One publication prunes at most two of the chosen versions
(`MAX_CATALOG_VERSIONS_PRUNED_PER_RUN`), the oldest created first; a
release's US and UK versions are created together, so two are one release's.
The evidence's `catalog_versions_left_to_prune` counts the chosen versions it
left, which the next publications prune. The first publication in an
environment after this was added therefore prunes the oldest release's
versions and leaves the rest, two per later publication, so that pruning
adds at most about 1.2 million deleted rows to a seed job whose publication
of a new version took 17 to 20 minutes in production, inside the job's
60-minute limit (`timeout-minutes` in `seed-v2-database.yml`). The code is
`policyengine_api/data/v2/catalog/publication_pruning.py`.

Pruning a version runs one transaction that deletes its current-law
`parameter_values` (rows of its parameters with no `policy_id`), its
current-law `dynamic_parameter_values` (rows of its
dynamic parameters with no `dynamic_id`), its `parameter_tree_children` rows
and its `parameter_search_files` rows, and sets its
`catalog_values_pruned_at`. It never deletes `parameters` or
`dynamic_parameters` rows, whose deletion would cascade to saved reforms' and
dynamics' values, and keeps the version's model version row, parameter nodes,
variables, regions and datasets, and every policy, dynamic and value a
policy or dynamic owns. The evidence's `deleted_rows` counts each table. This and the one-time rewrite of a tree stored without logical parameter
counts, above, are the two exceptions to the Alembic skill's rule
that the catalog seeder deletes no retained domain data; its scope is in
`docs/engineering/skills/alembic-migrations.md` ("Catalog pruning").

Each version's transaction takes the publication advisory lock, so it waits
for any other publisher, and then reads the model's stored versions again
and chooses again: a version that another publication committed meanwhile
made the rule keep is skipped, and reported neither as pruned nor as failed.

A version whose transaction raises an exception, of any kind, is rolled back
alone and the others are still pruned. Each failure is listed in the
evidence's `catalog_pruning_failures` with the country, version, exception
type and a message naming the database's error class and SQLSTATE, or for
any other exception only its class, and printed to stderr; the command still
succeeds, because the publication has committed, and the next publication
tries again. A failure to read the stored versions prunes nothing and is
listed once per country, with no version.

Publishing a pruned version again, as a release that installs it again does,
restores it inside the publication transaction: it inserts the version's
current-law values from the installed packages, with the same IDs, clears
`catalog_values_pruned_at`, compares the stored version with the staged
catalog as for any stored version, and writes its parameter tree and search
file as for a version that has none. The restored rows equal what the
version's first publication wrote.

For a pruned version, every metadata route that serves the deleted rows
answers 404 with `Cache-Control: no-store` and a message naming the country
and version and saying that its current-law values return when that
PolicyEngine.py version is installed again: `/v2/parameter-values`,
`/v2/parameter-values/{value_id}`, `/v2/parameters/children`,
`/v2/parameters/search-file` (also when revalidated with `If-None-Match`),
`/v2/model-catalog/variables` and `/v2/model-catalog/parameters`, which
embed current-law values, and the dynamic category's
`/v2/dynamic-parameter-values`, `/v2/dynamic-parameter-values/{value_id}`,
`/v2/model-catalog/dynamic-parameters` and `/v2/dynamic-parameters/children`.
The children route answers so too, although the rows its tree is built from
are kept, except from a selection a process kept from before the pruning
(below). The other metadata routes, which serve kept rows,
answer as before. The request names data the catalog no longer holds, so the
answer is a client error: the Public API records every response of 500 or more
at ERROR, so a 503 would count as a server error in the daily telemetry error
report. The one exception is the version the process runs, which a request
without `policyengine_version` selects: when it is pruned, the routes answer
503 with the same message and header, because the deployment, not the
request, is at fault, and the report should count it. A catalog that can't be
read still answers 503.

A process keeps each catalog version it has selected, with its
`catalog_values_pruned_at` as read then (`SelectedCatalogStore`), and the
whole-version bodies it has built (see "Response caching"), so a process
running while a version is pruned or restored answers as follows. Where
these say 404, the running version gets 503 instead, as above.

- **It selected the version before the pruning.** A read of the deleted rows
  that finds none reads `catalog_values_pruned_at` again and answers 404. A
  read that finds rows, possible only before the pruning committed, answers
  with them. Four reads need none of the deleted rows to answer:
  `/v2/model-catalog/variables` when no variable takes its parts from a
  parameter, `/v2/model-catalog/parameters` when none of the requested
  names is a parameter of the version, `/v2/model-catalog/dynamic-parameters`
  for a version without dynamic parameters, and `/v2/dynamic-parameters/children`
  always. With a selection from before the
  pruning these answer 200, holding none of the deleted data, while a process
  that selects the pruned version afresh answers them with 404, as it answers
  every route that serves deleted rows.
- **It built the version's `/v2/model-catalog/variables` body before the
  pruning.** It keeps serving that body, with a 200, and answers 304 to its
  `ETag`, for the life of the process. The body holds the values the version
  had, which are also what restoring the version writes, so it stays correct;
  it is never rebuilt from the pruned rows.
- **It selected the version while it was pruned.** Each read of the deleted
  rows first reads `catalog_values_pruned_at` again, one more query, and
  answers 404 without reading the rows while it is set. Once a publication
  has restored the version, the first such read finds it clear, selects the
  version again, keeps the new selection and answers 200; later reads need no
  extra query.

Deleted rows free space inside the tables for later publications to reuse;
PostgreSQL returns it to the operating system only after a `VACUUM FULL` or
an equivalent rewrite, which pruning doesn't run.

### Catalog table statistics

PostgreSQL's autovacuum analyzes a table again only after about a tenth of its
rows have changed. `parameters` keeps every published version (about 1.25
million rows on staging), and one release adds about 105,000, so a new
version's rows can stay out of the planner's statistics. On staging, after
6.17.1 was published on 2026-11-10, the planner estimated 1 parameter row for
US 6.17.1 instead of 102,530, chose to fetch and sort every parameter value of
that version, and `GET /v2/parameter-values?country_id=us&limit=1` took 43 to
47 seconds on every release until 2026-11-16. After a manual `ANALYZE
parameters` it walks `uq_parameters_model_version_name` and takes 4.1 ms
(UK: 4.9 ms).

Every publication therefore runs one `ANALYZE` over `datasets`,
`dynamic_parameter_values`, `dynamic_parameters`, `parameter_nodes`,
`parameter_tree_children`, `parameter_values`, `parameters`, `regions` and
`variables` once it has committed and pruned, and
lists them in the evidence's `catalog_tables_analyzed`. It takes a few seconds
and blocks no reads. A failed `ANALYZE` doesn't undo the publication: the
evidence lists no tables and names the failure in `catalog_statistics_failure`
(the database driver's error class and SQLSTATE, never its message), the
command prints it to stderr and still succeeds, and the next publication
analyzes again.

`ANALYZE` needs the table's owner or the `MAINTAIN` privilege (PostgreSQL 17),
and PostgreSQL skips any other table with only a warning. The migration role
owns the tables, so the manifest grants the catalog writer `MAINTAIN` on these
nine, the deploy's `apply` step grants it before publication runs, and
publication fails before writing anything if its role lacks it. PostgreSQL 17
has no narrower privilege: `MAINTAIN` also allows `VACUUM` (`FULL` included),
`CLUSTER`, `REINDEX`, `REFRESH MATERIALIZED VIEW` and `LOCK TABLE` on those
tables, though publication runs only `ANALYZE`. The code is
`policyengine_api/data/v2/catalog/publication_statistics.py`.

## Validation evidence and retry

Successful JSON evidence contains:

- the canonical PolicyEngine.py version;
- the dependency versions derived from its packaged manifest;
- catalog entity counts;
- fallback counts and omitted-region counts by country and region type, and
  the stored and staged region counts of any stored version whose regions were
  kept;
- the country, version, and previous and new years of any stored version whose
  time-period options were replaced (`updated_time_periods`);
- the model, version and row count of each catalog version whose parameter
  tree was written;
- the model, version and uncompressed and compressed sizes of each parameter
  search file written;
- the country, version and number of current-law values written back for
  each pruned version publication restored (`restored_catalog_versions`);
- the country, version and deleted row counts per table of each version
  pruned after the publication committed (`pruned_catalog_versions`), and the
  country, version, exception type and message of each pruning that failed
  (`catalog_pruning_failures`; see "Catalog pruning");
- the number of chosen versions left for later publications
  (`catalog_versions_left_to_prune`);
- the catalog tables analyzed after the publication
  (`catalog_tables_analyzed`), and the class of a failed `ANALYZE`
  (`catalog_statistics_failure`; see "Catalog table statistics");
- elapsed publication time; and
- a success outcome.

It must contain no database URL, credential, environment or project identity,
physical dataset location, dataset release identifier, digest, parameter
value, or generated catalog payload.

The initializer validates the complete normalized source before database
mutation. Publication then uses one PostgreSQL transaction, a transaction-level
advisory lock, private temporary staging tables, bounded `COPY` operations, and
set-based reconciliation. Before commit it compares persisted relationships and
counts, confirms input-only region defaults, and confirms canonical
parameter-value uniqueness. It doesn't count the stored simulations, reports
and dataset versions, because people save simulations and reports while a
release runs. The catalog writer role has no declared access to those tables,
so the database refuses any change that publication would make to them (see
"Table privileges" in `docs/engineering/skills/alembic-migrations.md`).

A failed attempt rolls back all catalog changes. Retry the same artifact only
after correcting the external failure. A matching retry preserves identifiers,
content, and row counts. Different normalized content under the same
PolicyEngine.py version fails for operator review, with an error naming the
first table that differs; it is never silently replaced. Regions and
time-period options are the exceptions, because both come from the Public API
rather than PolicyEngine.py: a stored version keeps the regions it was
published with (see "Source and regional dataset behavior"), and takes the
staged time-period options, with a warning and an evidence entry (see
"Time-period options"). A later PolicyEngine.py version adds a catalog version without
modifying earlier versioned rows, including their logical datasets,
regions, model descriptions, current-law IDs, and time-period options. The
only earlier rows it deletes are the current-law values, parameter trees and
search files of versions other than the installed one and the two most
recently published others, after its own publication has committed, and it
records that in their `catalog_values_pruned_at`; publishing such a version
again restores them identically (see "Catalog pruning").

## Production-scale qualification record

The Stage 9 implementation qualification used the locked PolicyEngine.py
5.2.0 distribution. Its manifest selected PolicyEngine Core 3.30.1,
PolicyEngine US 1.764.6, and PolicyEngine UK 2.90.2. Extraction produced 2
models, 2 model versions, 6,649 variables, 27,813 named parameter nodes, 99,006
parameters, 1,172,130 parameter values, 2 logical input datasets, and 826
regions. Publication took 24.120 seconds and added 7,968,103 bytes of measured
peak publisher memory. The US fallback summary reported 436 congressional
districts, 333 places, and 51 states.

The production-scale test that measured this,
`tests/integration/test_v2_catalog_publication_qualification.py`, was removed
with PolicyEngine/policyengine-api#4149: CI no longer loads the complete
catalog. Each release publishes and validates it against staging, then
production (`seed-v2-database.yml`), and the cross-database integration tests
publish selected parameter folders of the installed models and a catalog of
edge-case values (`docs/engineering/skills/testing.md`).

## Preview verification

Before either Cloud Run candidate is promoted, the release workflow runs
`tests/integration/test_live_v2_metadata.py` against its tagged URL. The test
forces runtime Secret Manager resolution and requests US and UK collections
for variables, parameters, parameter values, datasets, and regions, followed
by model resources and `GET /v2/economy-options`. It confirms that
parameter collection responses do not contain parameter values and that direct
resource requests remain bounded. The existing Cloud Run candidate test in the
same workflow continues to verify the unprefixed v1 metadata routes. A request
without a `policyengine_version` query parameter selects the exact
PolicyEngine.py version installed in that candidate artifact. It does not
select the newest database row. Also request a known published version with,
using the version pinned in the candidate's `pyproject.toml`, and confirm that
each response identifies that exact selected version.

A successful response has HTTP 200, `status: "ok"`, `message: null`, and a
typed `result`. Collection results contain `policyengine_version`, `items`,
`offset`, `limit`, and `has_more`; detail results contain
`policyengine_version` and `item`. A malformed or noncanonical explicit
version returns a typed HTTP 422 error. A valid explicit version that has not
been published for the country returns a typed HTTP 404 error. An absent
catalog for the candidate's installed default version returns a typed HTTP 503
service error. None of these outcomes reads or repairs v1. Unsupported
countries and methods
return typed client errors.

The same test loads each country's catalog in parts as a client starting
cold would: `GET /v2/model-catalog` for the running version, then
`/v2/model-catalog/variables` for that exact version twice (the second request
may be served by another instance, so its time is not necessarily a kept
response's) and once more with `If-None-Match`, which must return 304, then a
page of 500 parameters, one parameter's values (the two routes measured at
0.8–2.6 s and 0.5–0.65 s in production on 2026-10-21) and that parameter by
name. It appends each request's time and body size to the GitHub job summary,
even when an assertion fails, so every staging and production release records
these route times against its own catalog.

Request `GET /v2/openapi.json` and confirm that the public document contains
every documented resource path and explicit component schema references for
success and error responses.

Also request the unprefixed US and UK metadata endpoints and confirm their
responses still come from v1. Do not modify route selectors, internal callers,
or traffic rules to use `/v2` during Stage 9.

## Rollback

If Cloud Run candidate verification or activation fails, keep or restore
traffic on the exact preceding Cloud Run revision. The pre-candidate workflow
leaves that revision untouched.

Leave successfully published v2 catalog rows and the v2 schema in place. They
are dormant, additive, and safe for an idempotent retry. Do not delete catalog
rows, reset the database, or downgrade Alembic as part of application rollback.
A schema downgrade is a separate reviewed operator operation against the
reconfirmed v2 target. Because every Cloud Run revision selects its own
installed PolicyEngine.py version, a preceding artifact reads its existing
snapshot without a database-wide current-version setting. If that snapshot is
absent, run that artifact's compatible explicit initializer before making its
candidate eligible for traffic.

Catalog pruning keeps the installed PolicyEngine.py version and the two most
recently published others, which include the version the preceding revision
runs, also after one failed promotion, so traffic moved back to the preceding
revision reads a complete snapshot. A revision that runs any other stored
version may run a pruned one, and what it answers then depends on its code:

- A revision that includes catalog pruning answers 503 with
  `Cache-Control: no-store` on `/v2/parameter-values`,
  `/v2/parameter-values/{value_id}`, `/v2/parameters/children`,
  `/v2/parameters/search-file`, `/v2/model-catalog/variables` and
  `/v2/model-catalog/parameters` for its running version, so also for every
  request without `policyengine_version`. A request that names another pruned
  version gets 404 with the same header (503 before issue #4243). A revision
  with the dynamic parameter routes (C1 · 51) also answers so on
  `/v2/dynamic-parameter-values`, `/v2/dynamic-parameter-values/{value_id}`,
  `/v2/dynamic-parameters/children` and `/v2/model-catalog/dynamic-parameters`.
  Older revisions have no such routes.
- An older revision, from before catalog pruning, doesn't read
  `catalog_values_pruned_at`. For its running version, so also for every
  request without `policyengine_version`, it answers `/v2/parameter-values`,
  `/v2/model-catalog/parameters` and `/v2/model-catalog/variables` with 200s
  holding no current-law values, each with an `ETag` and
  `Cache-Control: public, max-age=300` (`max-age=86400` when the request names
  the version), so a client or shared cache can keep them for five minutes,
  or a day for a request naming the version.
  `/v2/parameters/children` and `/v2/parameters/search-file` answer 503, as
  for a version without a tree or search file, and
  `/v2/parameter-values/{value_id}` answers 404.

In both cases the deleted rows return only when a publication by code that
includes catalog pruning runs with that PolicyEngine.py version installed: a
release that installs it, or a run of `seed-v2-database.yml` from such a
commit. Moving traffic runs no publication, and an older revision's
publication couldn't restore them: its code has no restoration, and it
expects an older Alembic revision than the database's (see "Catalog
pruning").

A schema downgrade past revision `334859ef4fec` drops
`catalog_last_published_at` and `catalog_values_pruned_at`. From the head,
it first runs the later revisions' downgrades: `d417fe8b1b17`'s drops
`user_dynamics` with every saved dynamic, `4e30076d4b9f`'s adds the
dropped report columns back empty, `bc334f9877b7`'s drops
`cliff_impacts` with every simulation run's cliff results, `9d1d12a7ac58`'s
needs `dynamics` empty, `f519a77ba122`'s
drops `user_invitations` and needs no recorded change with source
`invitation`,
`94dc43079186`'s drops
`user_report_run_associations` with every user's report-run record, the
simulation and report keys, the runs' `forced` markers, the window runs' .py
versions and the one-unfailed-run indexes, and needs no report or report run
to exist, since `4e30076d4b9f`'s restored their labels and triggers empty,
`970be5d29283`'s drops `user_type_changes` with
every recorded change, `617f531f1506`'s needs no
user to be an author or an admin, and `1356f658347d`'s needs `simulations`
empty. A pruned version
then looks complete, but holds
no current-law values, parameter tree or search file: the parent revision's
code has no restoration, so its routes serve that version with empty values,
and its publication of that version fails the exact comparison of parameter
values, which stops the seed job. Downgrade past that revision only while no
version is pruned, which this query confirms by returning 0:

```sql
SELECT count(*) FROM tax_benefit_model_versions
WHERE catalog_values_pruned_at IS NOT NULL;
```

Otherwise first restore each pruned version that the revisions you return to
may install or serve, by running this revision's publication with that
PolicyEngine.py version installed, and accept that any version still pruned
serves empty values after the downgrade.
