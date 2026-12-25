# Canonical SPM household API contract

This contract is enabled only by an installed, certified US bundle that identifies
one SPM forecast file and scenario and supports the country `spm` constructor.
Installing a package version does not deploy the API or its simulation worker.

Whether a bundle predates this contract is decided by the installed country
model's capability, never by a bundle version string; the automated bundle update
moves those strings for unrelated countries and patch releases, and an allowlist
of known versions would turn a routine release into a rejection of every US
request. A bundle whose US model does not implement the `spm` constructor retains
its existing behavior when settings are omitted and rejects explicit SPM settings
with `SPM_SETTINGS_UNSUPPORTED`, whatever its version. A bundle whose US model
does implement the constructor but ships no certified `measurements.spm`
configuration fails closed with `SPM_CONFIGURATION_UNAVAILABLE`: such a
deployment also fails `/health`, so the release checks report the
condition rather than leaving it to individual requests. Other countries retain their
behavior and reject US-only SPM settings.

## PolicyEngine 6 compatibility

This API pins one exact `policyengine[models]` release in `pyproject.toml` and
the generic Docker image. That requirement installs the five package versions
recorded in that PolicyEngine.py release's bundle manifest:

- `policyengine`
- `policyengine-core`
- `policyengine-us`
- `policyengine-uk`
- `spm-calculator`

The same manifest identifies the certified US and UK data releases. The API
does not declare separate country-model or SPM calculator requirements. This
prevents an independently selected package version from disagreeing with the
tested combination in the manifest.

PolicyEngine.py 6 also records the exact SPM forecast file and default scenario
used for US calculations. The API resolves those values before it submits an
economy calculation. It then checks that the worker reports the same values and
that every completed result includes a receipt describing the forecast, scenario,
years, and geography it used. This is the concrete behavior referred to elsewhere
as SPM selection and provenance.

The API and simulation worker can be reviewed independently. Economy calculations
using this API version require a worker whose `/versions` response routes the
installed PolicyEngine.py version and reports the matching `canonical-spm-v1`
settings for it. Until such a worker is deployed, the API returns
`SPM_CONFIGURATION_UNAVAILABLE` instead of submitting a calculation to an
incompatible worker.

Every pull request, and every staging and production deploy, also runs
`.github/check-policyengine-bundle-supported.sh`. It fails unless the installed
PolicyEngine.py version is the `policyengine.latest` version that environment's
`/versions` response reports, so the API stays on the latest bundle the
simulation API has published. The API's economy requests name their
PolicyEngine.py version, and the simulation API routes them by it, so the check
doesn't compare the US and UK routes. [Simulation API PR 703](https://github.com/PolicyEngine/policyengine-sim-api/pull/703)
implements the corresponding worker package update.

The automated dependency updater changes the single `policyengine[models]`
requirement in `pyproject.toml` and the generic Docker image, refreshes `uv.lock`,
and checks all five installed distributions against the new manifest. Its pull
request description lists the five package versions and both certified data
release identifiers.

## Selecting a measurement

`GET /us/metadata` exposes `result.spm.available`. When true, `settings_schema`
is the public Pydantic schema and `defaults` contains the certified selection.
Clients must offer an explicit local/national choice before running SPM-dependent
household calculations. The web app requires that choice when support is
available. An omitted API choice does not infer national geography.

The `spm` object accepts only these fields:

| Field | Meaning |
| --- | --- |
| `forecast_content_sha256` | Optional expected hash; if supplied must equal the bundle's independently pinned artifact. |
| `scenario` | A scenario in that artifact; omission uses the certified default. |
| `geography_kind` | `county` (default), `national`, or `metro`. |
| `geography_id` | Required for `metro`; forbidden for `county` and `national`. |
| `county_vintage` | `"2020"`. |
| `as_of` | Optional information-date constraint accepted by the artifact. |

Unknown fields and invalid selections are rejected. Only the household's
`county_fips` input identifies a local county. Computed county, state, first county
in state and congressional district do not identify an SPM area. The full
canonical artifact supplies 2022–2036 measurements; no consumer CPI extrapolation
or congressional-district geographic factors are introduced.

`POST /us/calculate` and `/us/calculate-full` take settings beside the existing
household and policy objects:

```json
{
  "household": {
    "people": {"you": {"age": {"2026": 40}}},
    "households": {"household": {"members": ["you"], "state_code": {"2026": "CA"}}},
    "spm_units": {"unit": {"members": ["you"], "spm_unit_spm_threshold": {"2026": null}}}
  },
  "policy": {},
  "spm": {"geography_kind": "national"}
}
```

National is an explicit request, not a fallback for a missing county. A tax-only
request does not need geography or composition solely to construct a simulation
or read its provenance. SPM-dependent requests validate the required primitives
when the country calculates them. `/calculate-full` and stored household replay
request the full output set, which includes SPM dependencies.

### Choosing a measurement, or not

A measurement is chosen by a request that sends `spm`, or by the household whose
saved selection a replay reads. Omitting `spm` inherits the certified bundle's
defaults to construct the simulation but chooses nothing, and the two cases
differ in exactly one way:

- **A chosen measurement whose primitives are missing is a request error.** No
  county and no explicit geography, or no classified SPM adult, returns the typed
  400 below rather than a result with holes in it. The caller asked for this
  measurement, so the API does not quietly decline to compute it.
- **An inherited default is not a choice, so its dependants are merely
  unavailable.** Variables that need the missing primitive come back null, the
  way any other variable the model cannot compute does, and the rest of the
  calculation is returned normally with HTTP 200. An axes request spells that
  null as a correctly sized array of nulls beside a response warning, as it does
  for every other variable it cannot calculate.

Certifying a bundle therefore never makes an existing or newly created household
uncalculable. A state-only household saved before certification, with no saved
`spm`, still replays under any policy through
`GET /us/household/{id}/policy/{policy_id}` and through `/calculate-full`; its
SPM-dependent variables are null. This is the commitment clients may rely on: a
missing SPM primitive never turns a request that chose nothing into a 400.

The certified boundary itself is the exception, and it is deliberate. A bundle
whose measurement configuration this build cannot resolve — no certified
configuration for a model that implements the constructor, a manifest this API
cannot read, or an artifact that will not load — fails every US calculation with
a configuration code, whatever the caller sent, and also fails
`/health`: it is meant to stop a deployment rather than to be met on a
request. `GET /us/metadata` still answers, reporting `spm.available` false.

A country receipt this API cannot read in full is the same class of failure and
carries the same code, but it is found only on a calculation that produced a
receipt: readiness resolves settings and never constructs a simulation, so it
cannot report that one ahead of the requests. Whichever of them fails, the
message names the offending field and reason; no SPM message quotes validator
internals or their documentation URL, wherever the settings came from.

`POST /us/household` stores a selection only when the caller sent one. A
household created without `spm` keeps the household hash, the stored JSON and the
`GET /us/household/{id}` response shape it would have had before certification,
and its replay chooses nothing. Certification is still validated on that request,
so a bundle this build cannot serve is rejected; only the resolved defaults it
would have produced are left unwritten, because storing them would record a
choice the caller never made and make the household's own replay assert it.

An explicit `"spm": null` is not an omission. `POST /us/household`,
`/us/calculate` and `/us/calculate-full` reject it with `SPM_SETTINGS_INVALID`,
matching the v2 document validator and the simulation routes; omit the field to
inherit the certified defaults. On any other country the same routes reject an
`spm` key at all, null included, with `SPM_SETTINGS_UNSUPPORTED`, as
`POST /{country}/simulation` already did: there is no shape of it to correct.

Tax-only calculations can use periods outside the artifact's measurement years,
including a valid metro selection, without generating SPM receipts. When an SPM
dependency actually executes for an unsupported year, a request that chose the
measurement returns a structured failure with the calculator's typed
`SPM_YEAR_UNAVAILABLE` code; a request that chose nothing leaves that year's
dependants null like any other missing primitive, under the rule above. The API
preserves typed input errors and does not reclassify unrelated or untyped
`ValueError`s.

## Storage, replay and responses

`POST /us/household` accepts `spm` beside `data`.
`GET /us/household/{id}` returns it in `result.spm`, beside `household_json`.
When the caller sends one, the database stores the resolved selection atomically
in the existing household JSON and includes it in the household hash; a request
that sends none stores none, as above. Settings are removed from the entity
input object before calculation. All stored households are immutable, including
historical households without saved `spm` and households without a simulation.
`PUT /us/household/{id}` is unsupported and returns HTTP 405. Changing inputs,
labels or an SPM selection requires creating a new household. Clients should send
the saved `spm` when creating a replacement that keeps the same measurement.
The original household, simulations and reports retain their inputs, selection,
hash and model version.

When Stage11 household dual writes are selected, the same source transaction
retains a create event containing the household's stored selection, complete and
resolved when the caller sent one and absent when it did not. The v2 translation
preserves that saved selection in `household_data.spm` and includes it in
canonical household identity. It does not resolve the selection against
current bundle defaults. Historical documents without `spm` retain their
existing shape and identity. Household inputs and SPM settings use existing JSON
storage; no additional schema migration is required.

`GET /us/household/{id}/policy/{policy_id}` replays the stored selection under the
selected policy. No independent simulation-level override is supported. Top-level
`spm` on simulation POST/PATCH is rejected instead of silently ignored.

Successful canonical calculations add only `spm_provenance` beside `result`.
Its forecast, scenario, geography, county-vintage and as-of fields are the
complete resolved calculation configuration; completed results do not repeat
that configuration in a sibling `spm_config` field. A receipt describes the
measurement the simulation was constructed with, not a guarantee that every
SPM-dependent variable produced a value: a
calculation that never chose a measurement still carries the inherited one's
receipt beside its null cells. Read the values to learn which of them a
measurement produced. Provenance comes from the actual simulation and uses the
required compact `canonical-spm-provenance-v2` schema:

```json
{
  "schema_version": "canonical-spm-provenance-v2",
  "forecast_id": "canonical-spm-forecast",
  "forecast_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "scenario": "baseline",
  "geography_kind": "national",
  "geography_id": null,
  "county_vintage": "2020",
  "as_of": null,
  "years": ["2026"],
  "runtime_versions": {
    "policyengine": "6.2.1",
    "policyengine-core": "3.32.10",
    "policyengine-us": "2.2.1",
    "spm-calculator": "1.0.0"
  }
}
```

All fields are required. The four runtime-version values are non-null strings.
`years` is sorted and unique, and it is empty only when no SPM dependency ran.
Large diagnostic, mapping, request, effective-setting and source
objects from the country package are intentionally excluded from HTTP and
cache payloads. The compact receipt remains in JSON form through stored replay
and cache hits. Clients saving simulation outputs must retain this response
envelope.

`POST /us/simulation` takes `population_id`, `population_type` (`household` or
`geography`) and integer `policy_id`. It creates a pending record (HTTP 201) or
returns an existing record with its saved status (HTTP 200), and a geography
simulation's saved output; it does not run a calculation. Household simulations
use the linked household's selection.

US household references consisting entirely of ASCII digits share one numeric
identity across simulation lookup and comparison report linkage. For example, historical `"00001"` and new `"1"` can form a
comparison report, while each saved simulation and report input keeps its own
spelling. Suffixes, decimals, signs, whitespace and Unicode digits do not create
numeric aliases. Household immutability applies regardless of simulation linkage,
country, certification, or whether the household has saved `spm`.

`PATCH /us/simulation` identifies the record with body `id` and accepts `status`
(`pending`, `complete` or `error`), `output` and `error_message`. At least one
update field must be non-null, and `complete` requires non-null `output`. Store
the full calculation envelope inside `output`, including its
`spm_provenance`. A JSON-encoded output string is also accepted. This endpoint
validates the one compact SPM receipt strictly before storage. Completed output
that includes the former sibling `spm_config`, an old receipt or a rich receipt
is rejected rather than translated. Null update fields are ignored. The legacy `api_version` input
is ignored; writes record the installed country model version. Top-level `spm`,
even null, returns HTTP 400 `SPM_SETTINGS_UNSUPPORTED` on POST and PATCH.

`PATCH /{country}/simulation` and `PATCH /{country}/report` change nothing on a
simulation or a report that is `complete`, has its `output` and has a null
`active_run_id`. They answer 200 with the record as stored, and `message` says
that nothing changed. Any other record is updated, including one whose `output`
is empty, and a simulation whose `output` has the former `spm_config` or an old
receipt.

`PATCH` completes a report on geography simulations with the API's own finished
calculation, never with the `output` sent. A report completed before this rule
keeps the output it has until its cache version is outdated. The calculation is
the one `GET /{country}/economy/{reform}/over/{baseline}` answers for the report's
policies with only `region` and `time_period`. A `breakdown`, a budget window, or
a result for another `version` or `spm` selection is a different calculation and
doesn't complete a report.

For such a report, `PATCH` answers:

- 200 with `status` `complete` when the calculation is finished. It is stored, and
  the report's `error_message` is cleared. The request must still have a non-null
  `output`, which is ignored.
- 409 when there is no finished calculation. Finished ones are kept for up to 30
  days, and a new model or worker version starts new ones.
- 503 when the API can't check. Sending the update again may work.
- 400 when the report can't have a calculation: its simulations are on different
  places, one of them no longer exists, or its year or its UK region isn't
  available.
- 400 when `output` is the only field sent. With another `status` it is ignored.

A report answered with 400, 409 or 503 is unchanged.

POST, PATCH and `GET /us/simulation/{id}` return the simulation record inside
`result`. Non-string JSON `output` and `simulation_spec_json` are returned as
JSON-encoded strings, or null when absent. Stored scalar strings are returned
unchanged. A household simulation's `output` and `error_message` are always null
in these answers, whether or not they are stored, and so are those of a report on
household simulations in `POST /us/report`, `PATCH /us/report` and
`GET /us/report/{id}`. When a simulation the report names no longer exists, the
report returns these fields only if its stored kind is an economy one and every
simulation still present is a geography's. Their `status` still says whether the
calculation completed or failed. `active_run_id` identifies a pending/running run and becomes null when
inactive; `latest_successful_run_id` identifies the latest successful run. These
run fields and specification metadata may be null on historical records. The
legacy `GET /specification` document, which also described these request and
response shapes, has been removed; this section describes them.

HTTP response cache identity includes the normalized selection and model/bundle
versions, and validates certification before reading the cache. The stored
calculated-household cache uses schema version 5, includes the selection in
identity, and stores provenance atomically with the result and its
warnings. Missing, old, rich or mismatched canonical receipts are cache misses
and are recalculated rather than translated.

## Errors

SPM input failures return HTTP 400 in the existing validation envelope:

```json
{
  "status": "error",
  "message": "A county, explicit area, or national selection is required",
  "result": null,
  "errors": [{"code": "SPM_GEOGRAPHY_REQUIRED", "message": "A county, explicit area, or national selection is required"}]
}
```

`SPM_GEOGRAPHY_REQUIRED` indicates missing explicit geography for an SPM
dependency, including a county value that is not a five-digit FIPS code;
`SPM_GEOGRAPHY_UNAVAILABLE` indicates a syntactically valid but unknown county or area;
`SPM_COMPOSITION_REQUIRED` indicates no classified SPM adult. Country error text
is retained. `SPM_YEAR_UNAVAILABLE` indicates an unsupported measurement year.
Settings errors use `SPM_SETTINGS_INVALID`,
`SPM_SETTINGS_UNSUPPORTED`, or `SPM_CONFIGURATION_UNAVAILABLE`.

A stored household whose saved artifact hash is not the installed one returns
`SPM_CONFIGURATION_UNAVAILABLE` on replay, not `SPM_SETTINGS_INVALID`: the saved
selection is that household's identity rather than something this caller got
wrong, and the deployment is what cannot serve it. The same mismatch sent in a
request is still `SPM_SETTINGS_INVALID`. Error messages never quote validator
internals; a rejected selection reports the offending field and reason only.

## Economy worker selection

Both `GET /us/economy/{policy_id}/over/{baseline_policy_id}` and its
`/budget-window` counterpart accept `spm` as one URL-encoded JSON object in the
query string. For example, before URL encoding:

```text
/us/economy/123/over/456?region=us&time_period=2026&spm={"geography_kind":"national"}
/us/economy/123/over/456/budget-window?region=us&start_year=2026&window_size=2&spm={"geography_kind":"national"}
```

Use the client's query-encoding support to encode that JSON once. All query
parameters are scalar: repeated declared keys, undeclared query parameters,
malformed JSON, and duplicate or unknown fields inside the SPM object return
HTTP 400. An omitted `spm` inherits the certified default measurement, while a
misspelled parameter is rejected. `region` is required;
annual requests require `time_period`, while budget-window requests require
`start_year` and `window_size` (1–75, ending no later than 2099). Years use four
digits. An annual `time_period`, and a budget window's `start_year`, must be
one of the country's years in `/{country}/metadata`'s
`economy_options.time_period` (US 2024 to 2036, UK 2024 to 2032, from
`policyengine_api/economy_years.py`). Any other year returns HTTP 400 with the
code `DATASET_YEAR_UNAVAILABLE` in `errors`, before anything is read from the
cache or submitted, even when a result for that year is stored. A budget
window that starts in those years may end after them. Optional fields are `version` (installed country model version),
`target` (`general`, or annual-only `cliff`) and the annual-only `breakdown`.
Omitted `spm` inherits certified bundle defaults. The Flask parser's typed
models define these query rules; the legacy `GET /specification` document
that also declared them has been removed.

`breakdown=local_areas` asks the annual route for the UK constituency and
local-authority impacts only. It is a calculation option, so the request has
its own options hash and its own cached result. Any other value returns HTTP
400, and requests without `breakdown` keep their existing options hash. It is
accepted only for the UK, with `region` exactly `uk` or one UK country
(`country/england`, `country/scotland`, `country/wales` or
`country/northern_ireland`), and not with `target=cliff`; other
requests, including other spellings of those regions, return HTTP 400 before
anything is read from the cache or submitted. The API sends `"breakdown": "local_areas"` to the simulation API,
which computes the impacts in a run separate from the national result, and
returns its result (`kind: "local_areas"`) like any other economy result.
Besides `constituency_impact` and `local_authority_impact`, the result has
`constituency_withheld_codes` and `local_authority_withheld_codes`: the ONS
codes, sorted, of each level's areas that the run estimated but disclosure
control withheld, which the impact lists leave out. `[]` means none were
withheld. `null` or an absent field means the result doesn't report them, as
in results computed before the simulation API reported them. An area the run
never estimated, such as one with no households in the dataset, is not listed.
The API stores and returns these fields unchanged. A breakdown's options hash
also includes `breakdown_schema=2`, the version of the breakdown result, so a
breakdown cached before the result reported withheld codes is not returned and
the next request computes it again; hashes of requests without `breakdown`
don't include it. If
the simulation API refuses the request with HTTP 400 or 422, because the
deployed simulation API or the .py release it routes to cannot run breakdowns,
the route returns HTTP 502 with the simulation API's reason and stores
nothing, so a later request tries again. A breakdown job that fails (for
example by running out of time or memory on the local-area dataset), or that
completes without `kind: "local_areas"`, also returns HTTP 502. Its result is
not stored. Its error is kept for two minutes on that job's own record, so
every request in that time gets the same error, which says when a new
breakdown can be requested; then the record expires and the next request
submits a new job. Other jobs' records are not changed. A failed US state job
(`country_id` `us` with region `state/...`, or a bare state code) keeps its
error for two minutes in the same way, with a message that says when the
state can be requested again, so a client can retry one state of a
nationwide report's congressional districts. Any other failed job, such as
a national, congressional district or place job, is still stored and
returned again for the cache lifetime of 30 days, and so is a typed SPM
failure. A 502 for a stored failure also carries `retry_after_seconds`: the
whole seconds, rounded up, until lookups stop finding that failure (the
earlier of its record's expiry and its scope index's), after which the next
request submits a new job. It is null when no failure is stored, when the
next request would answer from a newer job (a late poll of a job that a newer
one replaced), or when the cache cannot be read. It is the longest wait: a deploy that changes the
versions or worker app a request resolves to starts a new run sooner. The
502 also carries `delete_after_seconds`: the whole seconds, rounded up, until
a `DELETE` on the same URL may remove that failure; 0 once it may, and null
whenever `retry_after_seconds` is null. Each instance counts the 10 seconds
on its own clock from the failure's recorded time, and the value is never
more than 10: if the instance that recorded the failure has a clock ahead of
the one answering, a `DELETE` sent after that wait can still get a 409 with
the seconds left, and if it is behind, a `DELETE` is accepted sooner. Like
`retry_after_seconds`, it assumes the next request answers from this failure:
after a deploy that changes the versions or worker app a request resolves
to, the `DELETE` finds nothing to remove (404) and the next GET starts a new
run anyway.

Before either economy route starts a job or replays a stored failure, it
checks the stored reform and baseline policies
(`policyengine_api/services/economy_policy_values.py`). Every value must pass
the value check a new policy gets (`policyengine_api/utils/policy_data_validation.py`):
a finite number, a boolean, null, a list, or `"Infinity"` or `"-Infinity"`,
also for a parameter given one value without periods. Every period key must be
one the simulation service reads: one date or a range of two, each read with
`strptime` and `%Y-%m-%d` (so unpadded months and days pass, unlike for new
policies), with the end no earlier than the start. Some policies saved before
the checks for new policies hold values no simulation can read, such as
amounts stored as text, and every job for them fails. For such a policy the route answers
HTTP 422 with `errors` listing each refused period key or value, with its
parameter (`name`), its `path` in the policy's data and the `policy_id`,
starts no job, stores nothing and logs the refusal at WARNING. A stored failure
of such a policy is answered with the same 422 instead of being replayed, and
a job already running for it is still polled until it fails. If the policies
can't be read before a replay, as during a database outage, the stored failure
is replayed as before and the skipped check is logged at WARNING.

`DELETE /<country_id>/economy/<policy_id>/over/<baseline_policy_id>` takes
the GET's query parameters, parsed by the same model, and acts on the stored
record the GET would answer from. It covers every failed job: national,
state, congressional district, place, UK and local-area breakdown jobs, and
typed SPM failures. It removes the record and its index entries, so the next
GET submits a new job, only when the record is a failure recorded at least
10 seconds earlier, and answers 204 with no body. A more recent failure gives
409 with `delete_after_seconds`. A record that is computing or complete gives
409 with `delete_after_seconds` null and is never removed: the record is
removed only if it still holds the failure that was checked, so a job a GET
submits meanwhile is left alone, and a late poll of the failed job cannot
write the removed failure back. 404 means nothing is stored that the GET
would answer from, so the next GET submits a new job (or answers `computing`
while another request is submitting one). A record whose stored value cannot
be decoded counts as nothing stored, for the DELETE as for the GET; when the
cache cannot be reached, or a record cannot be read from it, the answer is
500, never 404.
Invalid query parameters give
the GET's 400, and a request to the simulation service that gets no response
gives 502 with only `status`, `message` and `result`.

Before cache access or submission,
the API validates the selected worker application's `canonical-spm-v1` capability
from `/versions`, including agreement with the bundle's independently pinned
artifact hash. An old or uncertified worker returns `SPM_CONFIGURATION_UNAVAILABLE`.

Normalized settings are sent to both annual and budget-window jobs and participate
in economy cache identity. Results carry only `spm_provenance` using
`canonical-spm-comparison-v2`. `baseline` and `reform` each contain one compact
`receipt` plus an `execution_count`; the receipt collapses identical child
execution receipts without transporting a repeated list. Baseline and reform
receipts must be identical, and their receipt fields are the sole resolved SPM
configuration. Each budget-window annual row carries this field;
annual results expose it inside `result`, and budget-window results inside
`result.annualImpacts`. Stored results require matching settings and valid
receipts. Economy cache identity includes the comparison schema version, so old
entries are not selected and are recomputed rather than translated. Typed SPM input errors remain structured 400s
through asynchronous submission and polling. Poll-time typed failures retain
their code and message for the existing cache lifetime. Later reads replay that
failure after API service restarts without polling or resubmitting the failed
job. Canonical cache identity and runtime-bundle refresh rules still apply.

Completed US economy report outputs pass the same compact comparison validation
before `report_outputs` or `report_output_runs` persistence. Their report cache
identity uses schema version 4. Reads of earlier report records resolve
to a new pending record with no copied output, preventing another client from
receiving a previously stored rich receipt. Household report outputs are stored as
sent.

See the [canonical SPM worker PR](https://github.com/PolicyEngine/policyengine-sim-api/pull/677)
for the implemented worker paths and remaining coordinated release validation
checks. See [Simulation API PR 703](https://github.com/PolicyEngine/policyengine-sim-api/pull/703)
for the corresponding PolicyEngine.py 6.2.1 worker package update and compatibility
checks.


Partial selections preserve omitted fields in JSON; omissions inherit the certified
bundle defaults. The selection schema deliberately supplies no wire defaults,
so generated clients preserve that distinction. Resolved settings freeze all six
fields. Responses include all six fields, including explicit null values for
`geography_id` or `as_of`; receipt replay never substitutes current defaults.
