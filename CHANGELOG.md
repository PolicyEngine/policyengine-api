## [5.92.0] - 2026-12-31

### Added

- `GET /v2/parameters/search-file` takes an optional `format`, so a client can put the file format it reads in the address it caches; a format API v2 doesn't publish is refused with 422.


## [5.91.1] - 2026-12-30

### Changed

- A US state report's run gives its survey households, as a nationwide report's does.


## [5.91.0] - 2026-12-30

### Added

- The command that gives stored UK policies their parameters' current names now also moves each saved report whose report has never been calculated, and uses a policy copy that names an old parameter name, to the report with the new copy in its place. The simulation service finds or creates that report and starts no run, and the undo puts each saved report's old report back.


## [5.90.0] - 2026-12-30

### Added

- GET /v2/user-reports takes an optional user_household_id: with it, the page lists only the user-report associations that include that user-household association of the user's, those naming a household report of its household and the society-wide ones it is linked to.


## [5.89.1] - 2026-12-30

### Fixed

- US marginal tax rates from `/calculate` now count a household's pay, self-employment income and long-term capital gains. Before, many households with earnings and children, or with long-term gains, got rates that were far off, often below zero. Full calculations (`/calculate-full` and `/household/{id}/policy/{id}`) now leave unanswered inputs blank instead of counting them as answers, and still return them. They now also count a PIP or DLA award entered in Scotland, and the refundable earned income credits that a reform adds in Alabama, Kentucky, Mississippi, North Dakota or Ohio. They now also carry over pay, self-employment income and capital gains entered only for an earlier year, and other amounts entered for one person in a household of several. One-off amounts, such as a capital gain, therefore count again in later years unless the household enters zero for them.
- US results for 2027 now keep Medicaid for adults who don't meet the new federal work rules in the 31 states and D.C. that put off ending or refusing coverage for it. The model counts these adults as covered for all of 2027, although states can end coverage later in the year. Medicaid results for 2026 and 2028 don't change. This came with the PolicyEngine bundle 6.25.3 (policyengine-us 2.2.5), live since 5.83.5.


## [5.89.0] - 2026-12-28

### Added

- `GET /v2/model-catalog/dynamic-parameters` gives each folder's description in `node_descriptions`, and `GET /v2/dynamic-parameters/children` gives a folder its description.


## [5.88.0] - 2026-12-28

### Added

- A published report's page can show the report's households and charts of them across earnings.


## [5.87.0] - 2026-12-28

### Added

- `scripts/rewrite_stored_policies.py paths` gives stored UK policies their parameters' current paths, with a dry run, a closing check and an undo.

### Changed

- A UK policy or dynamic sent with an old path of a National Insurance rate or threshold, or with the US spelling of the labour-supply responses, is stored under the parameter's current path, on every route that creates one. One that sets a parameter under both names, with values that conflict, answers 400 and names both paths.


## [5.86.0] - 2026-12-28

### Added

- A saved report's owner can show its households to anyone with its link: `PATCH /v2/user-reports/{id}` takes `show_households`, and `GET /v2/shared-reports/{id}` lists them while it is true.
- `GET /v2/reports/{report_id}/survey-households` gives every survey household of a US nationwide report's run: its weight, people, congressional district, income tenth, and net income before and after the reform.


## [5.85.0] - 2026-12-28

### Added

- API v2 records whether a person archived each of their user-report, user-policy, user-household and user-dynamic associations: `PATCH` takes `archived`, every read and list answers it, and a saved report's shared and published reads say it. A team report can't be archived.


## [5.84.0] - 2026-12-28

### Removed

- Remove from API v2's database the two empty tables, and their two types, that were kept for custom totals of a report. Nothing reads or writes them.


## [5.83.5] - 2026-12-27

### Changed

- Naming a report of other years with `PATCH /v2/user-reports/{id}` now moves the saved report's household links instead of answering 409: a link for a year the new report doesn't calculate moves to its first year, or is deleted when that household already has a link there, and a household that can't be copied answers 422. A saved report or team report that names only an API v1 report can now be updated to name an API v2 report, and keeps its ID.
- Update the PolicyEngine bundle to 6.25.3.


## [5.83.4] - 2026-12-25

### Changed

- `GET /v2/shared-reports/{association_id}` always answers an empty `households`. The owner still reads the households linked to their saved report with `GET /v2/user-reports/{user_report_id}/households`.


## [5.83.3] - 2026-12-25

### Changed

- `PATCH /{country}/report` completes an economy report with the API's own finished calculation and ignores the `output` sent. It answers 409 when the API has no finished calculation for the report, 503 when it can't check, and 400 when only an `output` is sent; the report is then unchanged.


## [5.83.2] - 2026-12-25

### Changed

- `PATCH /{country}/simulation` and `PATCH /{country}/report` no longer change a record that is complete, has a non-empty output and has no active run. They answer 200 with the record as stored, and `message` says that nothing changed.


## [5.83.1] - 2026-12-25

### Changed

- `GET /v2/shared-reports/{association_id}` lists no `households` while the saved report is published, as its published page shows none. The owner still reads them with `GET /v2/user-reports/{user_report_id}/households`.


## [5.83.0] - 2026-12-24

### Changed

- SQLAlchemy's statement errors from the API v1 application's database engine no longer list the values sent with the statement.
- `output` and `error_message` are now null in the API v1 simulation and report answers (`GET /{country}/simulation/{id}`, `POST` and `PATCH /{country}/simulation`, and the same for `/{country}/report`) when the simulation, or a simulation the report names, is for a household. Geography simulations and society-wide reports still return theirs. When a simulation the report names no longer exists, the report returns these fields only if its stored kind is an economy one and every simulation still present is a geography's. The household mirror event command no longer prints `destination_household_id`.

### Removed

- `POST /v2/user-households` and `PATCH /v2/user-households/{association_id}` name a household only by its v2 `household_id`, and answer 422 to a body with `legacy_household_id`. Households already saved with a `legacy_household_id` are still returned with it, and can be listed by it, renamed, pointed at another `household_id` and deleted.


## [5.82.2] - 2026-12-23

### Fixed

- Accept household axes that carry fields the calculation doesn't read, such as `target`.


## [5.82.1] - 2026-12-23

### Fixed

- Household calculations report a clear input error when a number input is given text that isn't a number.


## [5.82.0] - 2026-12-22

### Removed

- Removed `GET /v2/households`, which listed stored households without a credential. Creating a household and reading one by ID are unchanged.


## [5.81.0] - 2026-12-22

### Added

- API v2's `GET /v2/parameters/children` and `GET /v2/dynamic-parameters/children` now give each folder its `logical_parameter_count`: how many logical parameters are at or below it, counted by the model explorer's rule, where a schedule's brackets and a breakdown's cases count once and `.abolition` parameters don't count (null on a parameter). Each tree counts only its own parameters, so `gov` counts fewer than the explorer's, which also holds model assumptions. A folder counts every logical parameter below it, whichever group the explorer shows it in: the UK's HMRC folders above Scotland's income tax rates count them, although the explorer shows them with the devolved governments. Catalog publication stores the count with each version's parameter tree, and writes again the tree of the version API v1 runs when it was stored without counts.


## [5.80.0] - 2026-12-22

### Added

- API v2's published reports take and give `image_credit`, a credit for the page's card image, and `hide_header_image`, which shows that image only on the research page's card. An edit removes the credit by sending `image_credit` as null.


## [5.79.0] - 2026-12-22

### Removed

- Deployments no longer use the `POLICYENGINE_GITHUB_MICRODATA_AUTH_TOKEN` GitHub token, which the API's datasets don't need: CI stops checking it, and the Cloud Run deploy stops copying it into Secret Manager and setting it on new revisions.


## [5.78.1] - 2026-12-22

### Changed

- API v1 reads a stored US report's tax figure from the budget row household_tax_and_federal_employer_payroll_tax, the name the simulation service will give it once it counts federal employer payroll tax, and still from household_tax for reports stored before.


## [5.78.0] - 2026-12-21

### Added

- API v2 now gives dashboards more from its catalog: `GET /v2/countries` names the country package and PolicyEngine.py versions each country runs on, every answer about a policy parameter has its `period` (null until API v1 installs a PolicyEngine.py release that publishes periods), and `GET /v2/parameters/children` gives each folder's `description`.
- Record which dashboard each request from the website is for, and open a GitHub issue from the daily telemetry error report when API v1 gives dashboards' calls to one route the same 4xx status at least 5 times in a day.

### Changed

- API v2 keeps each published report in one row of `published_reports`: the runs it has shown and its card image move there, and `published_report_versions` and `published_report_images` are dropped. `POST /v2/user-reports/{id}/publication` requires a `slug`, the last part of the page's address, and `PATCH` can change it; a slug another published report has or had gets 409. `GET /v2/published-reports` takes `slug` and lists the one page that has or had it, and every read of a page gives its current slug. An output card in a page's `content` takes `width` (`full` or `half`), `caption` and `side_text`. A version no longer has an `id`: `GET /v2/published-reports/{id}` takes `run_id` in place of `version_id`.


## [5.77.0] - 2026-12-21

### Removed

- Remove the two tables, and the types, that stored comparisons of API v2's results with API v1's from API v2's database, where nothing reads them any more. API v1's deployments no longer need the comparison's database role to exist.


## [5.76.6] - 2026-12-18

### Fixed

- A new version of API v1 can connect to API v2's database while the live version is connected, so its release no longer stops with refused connections. API v1 now uses the connection pooler's transaction mode, tries a refused connection again for up to five seconds, records why a connection failed, and cancels any statement that runs longer than five seconds.


## [5.76.5] - 2026-12-18

### Changed

- Remove the written rule that told agents never to merge API v1 pull requests with `gh pr merge --admin` or GitHub's option to bypass branch rules (`api.process.agents-never-bypass`). No check enforced it, and GitHub's own branch rules are unchanged.
- API v1 lets a server in when its Auth0 token's permissions hold `internal_api:access`, whatever its client ID, and no longer reads `PUBLIC_API_SERVER_CLIENT_IDS`. A server token without the permission gets 401 on every route, `GET /health` included. `PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=1` now needs `PUBLIC_API_SERVER_AUTH_ISSUER`, and each deployment job checks that its CI token holds the permission before it tests a candidate.

### Fixed

- An API v1 release no longer stops when someone saves a report or a simulation while it publishes the metadata catalog.


## [5.76.4] - 2026-12-18

### Fixed

- Household calculations no longer fail when a person or group name contains a slash, such as `Ann/Bo`.


## [5.76.3] - 2026-12-16

### Fixed

- Household calculations return policyengine-uk enum results, such as `region` and `tenure_type`, as their member names instead of null, with and without axes. API v1 now asks policyengine-core for names on every read (`decode_enums=True`). A number outside an enum's codes comes back as `"unknown"`, as core names it: with axes, where every value is recalculated, including given ones; and for a calculated value that copies such a code, such as `benunit_tenure_type` from a given `tenure_type`. Without axes, a value the request gave is returned as given.


## [5.76.2] - 2026-12-15

### Changed

- Name the installed .py and country package versions on every API v2 request to the simulation service, so API v2 reports, simulations and household calculations run on the same .py version as API v1's own, and a newer one deployed to the simulation service is used only once API v1 is upgraded.


## [5.76.1] - 2026-12-14

### Changed

- Update the PolicyEngine bundle from 6.20.5 to 6.25.2 (policyengine-core 3.43.0, policyengine-us 2.2.3, policyengine-uk 3.0.1), so US and UK economy jobs run in the simulation service's 6.25.2 app, where core builds no microsimulation weights for its own reads and policyengine-us builds each reform's tax-benefit system from the default system instead of reloading every parameter and variable file. Results change with policyengine-us 2.2.3's fixes (a reform to a parameter first dated after 2015 no longer changes years outside the reform's period), policyengine-uk 2.179.3 to 3.0.1 (for example, Wales's £100 Household Energy Payment in 2026-27), a newer certified UK data release, and .py's corrections to the survey-weighted Gini coefficient, quantile groups and UK ISA interest taken out of savings interest twice.


## [5.76.0] - 2026-12-11

### Added

- Reads of an API v2 user-report association now say whether its runs change only when its owner chooses (`owner_chooses_run`): true for an author's or admin's association, a team report, or a copy of one of those, and false for other users' associations. `GET /v2/shared-reports/{id}` and the owner's reads carry it. `POST /v2/user-reports` and `POST /v2/team-reports` take `copied_from_user_report_id`, the user-report association a copy is made from, which must be in the same country and name the same report; the copy's flag follows it, and only the owner's reads show the source. A v2 revision adds both columns and flags existing team reports and authors' and admins' associations.


## [5.75.0] - 2026-12-11

### Added

- Team reports (`/v2/team-reports`) may name an API v1 report output with `legacy_report_id`, as `/v2/user-reports` does, and a change of it sets the team report's `last_run_at`. The move of API v1 report outputs to API v2 reports now moves team reports too.

### Changed

- An update naming another API v2 report for a user-report association the move of API v1 report outputs left holding both references, a user's or a team report, now clears its API v1 report number instead of being refused with 400. One naming the same API v2 report keeps both references, and one naming an API v1 report number is still refused.


## [5.74.0] - 2026-12-09

### Added

- API v1 links a user's households to their society-wide reports. `GET` and `POST /v2/user-reports/{user_report_id}/households` list and add the user-household associations linked to a user-report association naming an economy report or a budget window, each for one year of the report and calculated in a new household report under the report's baseline and reform policies and dynamics; `copy_into_year: true` links a copy of a household of another year, moved into the link's year; a household that can't be copied (inputs for more than one year, or a value set by a period other than a year or `ETERNITY`) is refused with 422 whether or not `copy_into_year` is sent. `PATCH /v2/user-reports/{user_report_id}/households/{link_id}` sets the run of the household report the link shows, and `DELETE` removes the link. A `PATCH /v2/user-reports/{association_id}` naming another report, or a `PATCH /v2/user-households/{association_id}` naming another household, moves the association's links to new household reports under the new report, or of the new household (copied into a link's year where it needs it), and answers 409, changing nothing, when the new report isn't an economy report or a budget window calculating every linked year, or when the association or its links changed while the household reports were created. `GET /v2/shared-reports/{association_id}` lists the user-report association's links as `households`, in the order they were added: each link's ID, its user-household association's name, the year, the household report, the household that report calculates and the run the page shows, without the owner's IDs. `GET /v2/me/export` lists the user's links as `user_report_households`, with the fields the link routes answer.


## [5.73.0] - 2026-12-09

### Added

- API v2 adds team reports, user-report associations with no user: a server whose token carries the `team_reports:write` permission creates, reads, changes and deletes its own through `/v2/team-reports`, which runs the same code as `/v2/user-reports`, and anyone holding a team report's ID reads it through `/v2/shared-reports/{id}`. `user_report_associations.user_id` is now nullable, beside a new `created_by_client_id`, and so is `user_id` in the user-report responses' schema.


## [5.72.0] - 2026-12-08

### Added

- API v1's `/v2/reports` takes the variables a household report's runs calculate, on creating the report and on running it again, and reading a household report names the variables each side's run calculates (`calculated_variables`). `POST /v2/reports/{report_id}/runs/{run_id}/household-calculations` requests extra calculations of a household report's run, and `GET /v2/household-run-calculations/{calculation_id}` reads one.


## [5.71.0] - 2026-12-04

### Added

- API v2's database stores the variables each household simulation run calculated, household runs' stored extra calculations, and links from an economy report's saved row to household reports' saved rows of the same owner and country.


## [5.70.1] - 2026-12-04

### Changed

- Test catalog publication of installed US bracket scales on the American Opportunity Credit schedule instead of the IRS premium tax credit phase-out folder, which policyengine-us is removing.


## [5.70.0] - 2026-12-04

### Added

- Saved reports keep the growth settings of their reform's indexed changes again, for now. `/v2/user-reports` saves and updates store in `provisions` the `path` and the `growth`, `growth_start`, `growth_base`, `growth_round_to` and `growth_round` keys of each change whose `growth` is `current_law` or an index, and discard other changes and every value, label and dated schedule; a change's `breadcrumb`, `baseline_value` and `value` are now optional. The owner's reads, `/v2/shared-reports/{id}`, `/v2/me/export` and `/v2/admin/users/{user_id}/saved-items` return the settings, and rows that still hold a full copy of the reform's changes are read down to them. API v2 maps `user_report_associations.provisions` again, with no revision; published reports still don't return it. A later change moves the settings into policies and drops the column.


## [5.69.1] - 2026-12-04

### Changed

- Every API v2 report now names its type in `reports.type`: `economy`, `household` or `budget_window`. A v2 revision sets each stored report's type from whether it names a household or has a budget window (the simulation service stored budget windows as `economy` before), then makes the column required and adds the check `ck_reports_type`, which refuses a type that disagrees with those columns. API v1 reads the stored type to tell report types apart, and saving or updating a saved report reads the report it names once.


## [5.69.0] - 2026-12-03

### Removed

- Saved reports no longer store a copy of their reform's changes: `/v2/user-reports`, `/v2/shared-reports/{id}`, `/v2/me/export`, `/v2/admin/users/{user_id}/saved-items` and published reports no longer return `provisions`, and API v1 stops mapping `user_report_associations.provisions`. Rows saved before keep their copies, which nothing reads, until a later revision drops the column. Saves and updates still accept `provisions` from older app builds and discard it.


## [5.68.1] - 2026-12-03

### Fixed

- Update the PolicyEngine bundle to 6.20.5. From 6.0.0 to 6.20.4, .py built US simulations from a dataset without listing most of the dataset's inputs, so policyengine-us recalculated marginal tax rates without the household's income other than earnings, its age and its location, and `target=cliff` economy results counted the lost income as cliff gaps. 6.20.5 lists the inputs, so US marginal tax rates and `target=cliff` results calculated from datasets keep the household's inputs. US labor supply responses, which read marginal tax rates, change too: in .py's example, one earner's response to a reform moves from -$591.09 to policyengine-us's -$655.38.


## [5.68.0] - 2026-12-03

### Added

- `POST /v2/household-calculations` accepts `variables`, a list of at most 10,000 distinct variable names, for a stored household and for one given in the request: the simulation service adds each listed variable where the household has no value for the year and calculates it, as `add_missing_variables: true` does for every variable. API v1 refuses with a 422 (`code` `unknown_variables`, naming them) any listed name the running catalog version lacks, checking none when that .py version has no published catalog for the country; it refuses a list given with `add_missing_variables` true, and sends the list to the simulation service only when it is given.


## [5.67.2] - 2026-12-03

### Fixed

- Stop serving economy results and saved reports from before the UK budget headline counted employer National Insurance (PolicyEngine/policyengine-sim-api#1171). Each one is calculated again the next time it is requested, US ones included.


## [5.67.1] - 2026-12-02

### Fixed

- Stored UK reports read their tax and benefit budget figures from the `gov_tax` and `gov_spending` rows the simulation service writes from PolicyEngine/policyengine-sim-api#1171, which count employer National Insurance, and fall back to `household_tax` and `household_benefits` for reports stored before it.


## [5.67.0] - 2026-12-02

### Added

- A saved report (`/v2/user-reports`) stores which run of its report its page shows, as `current_run_id`: one of the report's runs, or a budget window's budget-window run. The owner sets it when saving the report and with `PATCH`, which refuses a run of another report and clears it when naming another report without one of its runs; the owner's reads and `GET /v2/shared-reports/{id}` return it.


## [5.66.1] - 2026-12-02

### Changed

- Update the PolicyEngine bundle to 6.20.4. Its inequality outputs rank households with equal incomes in the order of their rows, so a report gives the same Gini coefficient and income shares on every host. It also brings in 6.20.1 to 6.20.3: policyengine-uk 2.179.2, policyengine-core 3.34.10 and a new certified UK data release, which change UK household calculations, UK metadata and UK economy results. policyengine-core's reform and caching fixes may also change some US household results, and the /v2/ model catalog gets a 6.20.4 version for both countries.


## [5.66.0] - 2026-12-01

### Added

- Add API v1's one-time command that gives saved reforms, saved households and saved reports holding only an API v1 reference their API v2 records, splitting each API v1 policy's model assumptions into a dynamic, with a dry run, a mode that drops parameters the running catalog lacks, and a closing check. Each saved report's report is found or created through the simulation service's `POST /reports/without-run`, which starts no run.

### Changed

- API v1's staging Cloud Run service lets a request run for up to 900 seconds instead of 300, so a slow household calculation on staging answers instead of ending in a 504 while it keeps running. Production keeps 300 seconds.


## [5.65.0] - 2026-12-01

### Added

- `POST /v2/household-calculations` also calculates a household given in the request, `{country_id, year, household, policy?, axes?, add_missing_variables?, spm?}`, with one plain value per variable for that year, or values by month of that year: API v1 checks it and the parameter values against the running catalog, sends them to the simulation service, and answers with no household or policy ID, storing neither.


## [5.64.0] - 2026-12-01

### Added

- GET /v2/reports/{report_id} takes year to read one year of a budget window as an economy report: the window's definition, that year's report run of the window run read (by run_id, or as a read without year picks it), and once that run has succeeded, the year's full economy result. A year outside the window answers 404, and year on a report that is not a budget window 422.


## [5.63.0] - 2026-12-01

### Added

- Annual economy responses also relay, while a run is computing, the expected durations and elapsed times the simulation entrypoint reports for a running job: `expected_duration_seconds`, `expected_duration_p90_seconds`, `stage_expected_seconds` and `estimate_sample_count`, from a progress plan measured on production runs, and the server-measured `elapsed_seconds` and `stage_elapsed_seconds`. They are read apart from the stage fields, so an invalid one never drops the stage fields: an invalid elapsed time is left out alone, and an invalid figure from the measured plan leaves out that plan's four fields.


## [5.62.0] - 2026-11-30

### Added

- Anyone can list a country's published reports as the research page's cards at `GET /v2/published-reports` (title, summary, authors, tags, `report_data_last_modified` and the card image); authors and admins can upload and remove a published report's card image (`PUT` and `DELETE /v2/user-reports/{id}/publication/image`; PNG, JPEG or WebP, at most 1 MiB), which anyone reads at `GET /v2/published-reports/{id}/image`.

### Changed

- API v2 policies and dynamics now hold up to 5,000 dated values, up from 1,000, so the dual-write copy and the migration accept the largest real v1 policy (2,638 values).


## [5.61.0] - 2026-11-30

### Added

- Household jobs can hold a household and parameter values sent in the request instead of naming a stored household and policy, `GET /v2/household-calculations/{calculation_id}` answers a null `household_id` for such a job, and the simulation service's Modal worker role may delete household jobs.


## [5.60.0] - 2026-11-30

### Added

- Authors and admins can publish one of their saved reports as a public, read-only page (`POST /v2/user-reports/{id}/publication`), edit it, move it to a newer succeeded run as a new version, and withdraw it; anyone reads a published report, with no credential, at `GET /v2/published-reports/{id}`.


## [5.59.1] - 2026-11-27

### Changed

- API v1 sends its requests to the simulation service (household calculations, simulations, reports and report re-runs) through the generated `policyengine-api-simulation-client`, pinned to 0.20261127.430; the requests, and the answers API v1 gives its callers, are unchanged.


## [5.59.0] - 2026-11-27

### Removed

- `parameter_values` no longer has `dynamic_id`: since revision `7f7335f0eb31` a dynamic's values are `dynamic_parameter_values` rows. Revision `1c651058fac5` drops the column with its key to `dynamics`, the single-owner check `ck_parameter_values_single_owner` and the per-dynamic index `uq_parameter_values_dynamic_parameter_start_date`, and replaces the current-law index with `uq_parameter_values_current_law_parameter_start_date` on `policy_id IS NULL`. A `parameter_values` row is now a policy's value or a current-law value.


## [5.58.1] - 2026-11-27

### Changed

- API v1 no longer reads or writes `parameter_values.dynamic_id`, which no row has set since dynamics' values moved to `dynamic_parameter_values`; the table keeps the column until a later release drops it, and this release keeps serving once it does.


## [5.58.0] - 2026-11-27

### Added

- API v1 serves dynamic parameters and their current-law values apart from policy parameters, US `simulation.*` included: `GET /v2/dynamic-parameters` (with `/{parameter_id}` and `/children?settable=true`), `GET /v2/dynamic-parameter-values` (with `/{value_id}`) and `GET /v2/model-catalog/dynamic-parameters`, which returns a version's whole category in one response.

### Fixed

- Request logs of the `/v2/model-catalog` routes record Supabase as their database read source and no write source, as the other v2 metadata reads do, instead of the sources `DB_READ_METADATA` and `DB_WRITE_METADATA` select for the `metadata` route group.


## [5.57.2] - 2026-11-26

### Changed

- Model assumptions (`gov.simulation.`, US `simulation.` and UK `gov.dynamic.`) and their values are kept in their own tables, `dynamic_parameters` and `dynamic_parameter_values`. Revision `7f7335f0eb31` moves every stored version's rows there with their IDs, together with every dynamic's values, and refuses to run while a policy value names one, and a read-only step in the v2 seed workflow checks the same first. Catalog publication writes, compares, restores and prunes both tables. The parameter tree and the parameter search file, now format 2, no longer list model assumptions. Dynamics, the v1-to-v2 policy copy and the named 422s on `/v2/policies` and `/v2/dynamics` read the new tables, and every role's grants cover them. The one-time `scripts/split_v2_policy_copies.py` is removed: once its run has split the stored policy copies, it has nothing left to split.


## [5.57.1] - 2026-11-26

### Changed

- UK `gov.dynamic.` parameters (in policyengine-uk 2.174.1, the yes/no switch `gov.dynamic.obr_labour_supply_assumptions`) are now model assumptions, like `gov.simulation.`: `POST /v2/policies` refuses them with 422 `dynamic_parameters`, `POST /v2/dynamics` accepts them, and the v1-to-v2 policy copy puts them in the copy's dynamic. A new command, `scripts/split_v2_policy_copies.py`, splits every stored v2 policy that sets a model assumption into a policy and a dynamic on its own catalog version, re-points its legacy policy mappings and saved policies (giving each saved policy's owner a saved dynamic with its name), and deletes the old policy once nothing names it; it only lists what it would change unless given `--apply`, and runs as a temporary database role (`docs/migration/stage-10-v2-policies.md`).


## [5.57.0] - 2026-11-26

### Added

- `/v2/household-calculations` and household reports on `/v2/reports` take an optional `dynamic_id` (each report side its own), checked as economy reports check one: 404 when the request's country does not store it, and 422 `missing_parameters` for parameters the running catalog version lacks. API v1 sends a named dynamic to the simulation service, which applies it, and household calculations answer the `dynamic_id` they apply.


## [5.56.0] - 2026-11-25

### Added

- Let users save named dynamics, as they save policies: `user_dynamics` holds the owner (a signed-in user or a signed-out browser), the country, a dynamic stored in that country, and a name and description. `POST /v2/user-dynamics` saves one (201), refusing an unknown dynamic (404) and another country's (400); `GET /v2/user-dynamics` lists the caller's saved dynamics, optionally for one `dynamic_id`; and `GET`, `PATCH` (rename, or repoint to another dynamic) and `DELETE` `/v2/user-dynamics/{association_id}` act on one, answering 404 for another user's. Saved dynamics are deleted with their user, move to the account at sign-in, and are listed in `dynamics` in `GET /v2/me/export` and the admin saved-items read. A dynamic that users have saved can't be deleted. API v1 doesn't copy v1 saved policies into saved dynamics, since it no longer writes v1 saved policies; the migration of existing rows creates them.


## [5.55.0] - 2026-11-25

### Removed

- The v2 database no longer stores a label, description or user on reports, a trigger on report runs or budget-window runs, or cliff results on report runs. A report's name and description are on each user's saved report, each user's trigger is on their record of the run, and cliffs are each simulation run's cliff results.
- `/v2/reports` run items and budget-window run items no longer have a `trigger` field: a run is shared between requests, and each user's trigger is on their record of it. API v1 no longer selects or writes the per-user columns of reports, report runs and budget-window runs, which a later database revision drops.


## [5.54.1] - 2026-11-25

### Changed

- `/v2/reports` reads a report run's cliff impact from its two simulation runs' cliff results, never from the report run's own cliff columns, and each economy report read gives `cliffs`: how far each side's cliff calculation has got. `POST /v2/reports/{report_id}/runs` takes `include_cliffs`, which a household report or budget window refuses with 422. A simulation service that doesn't calculate cliffs per simulation run refuses `include_cliffs: true` with 422, on creates and re-runs alike.


## [5.54.0] - 2026-11-24

### Added

- The v2 database can store one cliff result per simulation run, its cliff gap and cliff share, with the state of its calculation. The simulation service may start each calculation, its Modal workers may write the result, and API v1 may read it.

### Changed

- API v1 runs every database statement through SQLAlchemy's ORM, in its production code, scripts and tests, and rule api.data.orm-only enforces it; the few statements SQLAlchemy can't express, such as GRANT and COPY, are named exceptions. Commands, their arguments and their environment variables are unchanged.


## [5.53.0] - 2026-11-19

### Added

- Store dynamics, a simulation's model assumptions, as policies are stored: once per country, catalog version and content hash, with no name or description. `POST /v2/dynamics` finds or creates one (201 or 200) from parameters under `gov.simulation`, and in the US also `simulation`, refusing other parameters and an empty dynamic with 422, and `GET /v2/dynamics/{dynamic_id}` reads one in its country. `POST /v2/policies` refuses those parameters with 422 (code `dynamic_parameters`, naming them). `/v2/simulations` and `/v2/reports` refuse a dynamic the country does not store (404) or one that sets parameters the running catalog lacks (422 `missing_parameters`). The v1-to-v2 policy copy splits a v1 policy's `gov.simulation` and US `simulation` values into a dynamic, rewriting the UK's old `labor_supply_responses` spelling, and maps each v1 policy to its policy and dynamic (`legacy_policy_mappings.dynamic_id`).


## [5.52.2] - 2026-11-18

### Changed

- Document which Auth0 tenant issues each token API v1 accepts or requests in staging and production.


## [5.52.1] - 2026-11-17

### Changed

- Requests to api.policyengine.org without an Authorization header, outside the Public API's public routes, are refused at the load balancer with 403 instead of reaching the Public API, which answers them with 401; the Cloud Armor runbook records the rules.


## [5.52.0] - 2026-11-17

### Added

- `POST /v2/reports` takes `data_source: "local_area_dataset"` on an economy report and passes it to the simulation service, which calculates a UK-wide or nation report on the dataset its catalog gives local areas. Every report read answers its `dataset_independent_key`, `GET /v2/reports?dataset_independent_key=` finds the country's reports that share one, and a local-area report's read says `data_source` and lists the constituency and local-authority codes disclosure control withheld.


## [5.51.0] - 2026-11-17

### Added

- `/v2/reports` records each user's report runs and reads a report as each user sees it. `POST /v2/reports` and `POST /v2/reports/{report_id}/runs` take an optional user credential (a bearer access token, the `PolicyEngine-Unauthenticated-User` header, or a server forwarding either); with one, the request is recorded in `user_report_run_associations` for the run it ended on, created or joined (each year's report run for a budget window), and the user's saved reports of the report take that time as `last_run_at`. Both answer the report with the run the simulation service named, which needn't be its newest, and name it as `run_id` when the report can't be read back (502) or the request can't be recorded (503); only admin users may force a re-run. `GET /v2/reports/{report_id}?run_id=` reads a chosen run; without `run_id`, a read answers the requesting user's newest recorded run, else the newest succeeded run that wasn't forced, else the newest run that wasn't forced. A report's label and description are the requesting user's saved report's, null without one; a create's `label` and `description` are optional and no longer sent to the simulation service. A saved detailed-save report's `last_run_at` is its owner's newest request, and a sign-in that merges a browser into an existing account moves the browser's run records with it.
- Offer 2036 as a US society-wide year (US 2024 to 2036), for the PolicyEngine bundle whose SPM forecast covers 2022–2036.

### Removed

- `POST /v2/reports` and `POST /v2/simulations` no longer take `dataset_name`, and the Public API no longer sends it to the simulation service: a report or simulation calculates on the dataset the catalog gives its region.


## [5.50.2] - 2026-11-17

### Fixed

- The release workflow's Cloud Run image cleanup no longer fails on images built on Ubuntu 26.04 runners, and it keeps the images of the 15 most recent releases again. The Cloud Run image build turns off Docker's provenance attestation, so each release pushes one image manifest instead of an image index and two manifests.


## [5.50.1] - 2026-11-17

### Changed

- Update the PolicyEngine bundle to 6.20.0.
- A v2 metadata read that answers the generic 503 or the 500 now records one runtime event, `v2_metadata_read_failed`, naming the route, the error's class and failure category, the error classes in its cause chain, the database's SQLSTATE and whether the connection was lost, without any error message.

### Fixed

- Catalog publication now refreshes PostgreSQL's statistics of the catalog tables after every publication, so a new version's rows no longer leave `GET /v2/parameter-values` planned as if the version had one parameter (43 to 47 seconds on staging, 4.1 ms after `ANALYZE`); a failed refresh is reported in the publication's summary and repeated by the next one. The catalog writer role gains `MAINTAIN` on those tables.
- The v2 privilege reconciliation now revokes a privilege a role holds on a whole table when the manifest declares it for named columns only, such as the `UPDATE` new tables' default privileges give the runtime role on `user_type_changes`, and grants those columns again, so the deploy's privilege verification passes.


## [5.50.0] - 2026-11-16

### Added

- Admins invite an email address to become an author or admin, and a signed-in user with that verified Auth0 email accepts the invitation; every type change emails the user through Postmark, and `GET /v2/me` reports the latest type change until the user dismisses it.


## [5.49.0] - 2026-11-16

### Added

- The detailed-save database can share identical simulations, reports and runs. `simulations` and `reports` gain optional key columns (`key_version`, `definition_key`, and on reports `dataset_independent_key`), unique on the key and its version; `simulation_runs` and `report_runs` gain a `forced` marker, false by default; partial unique indexes allow one run that hasn't failed and isn't forced per simulation, year, catalog version and package versions, and per report and package versions outside budget windows; `budget_window_runs` records its .py version, with one window run per report and version set that hasn't failed and isn't recalculated; the new `user_report_run_associations` table records each user's request for a report run, which the Public API's runtime role reads, inserts and deletes; and `reports.label`, `report_runs.trigger` and `budget_window_runs.trigger` become nullable, so `/v2/reports` answers a shared report's `label` and a shared run's `trigger` as null.


## [5.48.0] - 2026-11-13

### Added

- The v2 database gains a `withheld_area_codes` table: one row per UK constituency or local authority that disclosure control withheld from a report run's local-area results, keyed by the report run and its two simulation runs. The simulation service's Modal workers may insert its rows and the Public API may read them; no route reads it yet.


## [5.47.0] - 2026-11-13

### Added

- `/v2/reports` runs a report again and lists its runs, for economy reports, household reports and budget windows. `POST /v2/reports/{report_id}/runs?country_id=` (body `{"force": false}`) checks the report's country and the policies its simulations name, as a new report of its kind is checked, then has the simulation service create and start the report's new run on its default worker's versions, reusing each side's successful simulation run on those versions unless `force` is true (a household report's sides are always calculated again); it answers 201 with the report and its new run, 409 naming the run when one is pending or running, and keeps every earlier run. `GET /v2/reports/{report_id}/runs?country_id=` lists the report's runs, newest first (a budget window's budget-window runs, each with its years), each with its `country_package_version` and `policyengine_version`, beside the versions the Public API runs now, so a caller can mark a report whose newest run is on older versions as out of date. The simulation service's 409 `rerun_not_supported`, for a report it does not run again, is passed on.


## [5.46.1] - 2026-11-13

### Fixed

- The economy routes now log a request they refuse with 400 or 404 (a year outside the country's years, an unknown region or other invalid setting, or a policy the country does not have) at WARNING instead of ERROR, so refused requests no longer form error groups in the telemetry error report. Every other failure is still logged at ERROR.
- A household calculation (`POST /<country_id>/calculate` or `/calculate-full`) now answers 400, listing each problem, for a `policy` the calculation can't read, instead of a 500 after several seconds: a policy that isn't an object, a parameter not set to an object of period keys, a period key neither the US nor the UK model reads, or a value its parameter can't take, such as `null`, a list or non-numeric text for a number.


## [5.46.0] - 2026-11-13

### Added

- `/v2/reports` serves household reports: `POST /v2/reports` with `kind` `household` takes a stored household, a baseline policy and an optional reform policy (null for a report of the baseline alone), and has the simulation service create the report and its household simulations (one for each policy), which calculate the household's default year with every variable the household lacks added. It answers 422 for a country without household calculations (a household-only country has them) and for a household with no default year, and 404 for a household the country does not store, before asking the simulation service. Reading or listing a household report answers it with its newest run; a read adds each simulation's calculated household once that run has succeeded, and each side's calculation error once it has failed.


## [5.45.0] - 2026-11-13

### Added

- Admins can delete a signed-in user's account, saved records and Auth0 users with `DELETE /v2/admin/users/{user_id}`, as `DELETE /v2/me` deletes one's own; the only admin's own deletion is refused, and each deletion is recorded with the admin's and the user's v2 IDs.
- `/v2/reports` serves budget windows: a report comparing a baseline and a reform in each year of a window of 1 to 75 years, ending in 2200 or earlier. `POST /v2/reports` takes `kind` `budget_window` with the first `year` and `budget_window_size`, checks it as an economy report is, and has the simulation service create it. `GET /v2/reports/{report_id}` and the report listing answer a budget window with its newest budget-window run and that run's years, each a report run with its own status and versions; once the run has succeeded, the read gives today's budget-window result, each year's budget figures and their totals, rebuilt from each year's stored rows. A saved report naming a detailed-save report must give that report's own budget window as `budget_window_years` (none for a window shorter than two years), or is refused with 400.

### Changed

- `DELETE /v2/me` now tries to delete the Auth0 user of every one of the account's sign-in identities before it answers 502, instead of stopping at the first failure, and its `auth0_user_deletion_failed` WARNING record now also carries `auth0_user_count` and `undeleted_auth0_user_count`. A retry still deletes only the Auth0 user of the token's own identity.


## [5.44.0] - 2026-11-12

### Added

- Admins can read any signed-in v2 user's saved policies, households, simulations and reports, in every country, at `GET /v2/admin/users/{user_id}/saved-items`; each read is recorded with the admin's and the user's IDs.


## [5.43.0] - 2026-11-12

### Added

- `POST /v2/reports` and `POST /v2/simulations` refuse a policy that sets parameters the running catalog version no longer has, as `POST /v2/household-calculations` does: they answer 422 with code `missing_parameters`, naming those parameters, and the simulation service is not asked, so no run starts. A report checks its baseline's policy, then its reform's. A catalog that cannot be read during the check answers 503.

### Changed

- The Modal workers' v2 database role may update a budget-window run's status, error message, start, completion and update times, so the workers can mark a window succeeded when its last year finishes or failed when a year fails; the simulation service's role may update the same columns except the start time, so it can fail a window at once when Modal refuses its first years' calls. Neither role may change anything else about a window run.


## [5.42.0] - 2026-11-12

### Added

- Add `/v2/reports` and `/v2/simulations`: create economy reports and simulations through the simulation service, read a report with its newest run, that run's economy result and the versions the Public API runs, list up to 25 named reports, and read a simulation with its newest run. A create answers 422 when the simulation service refuses the caller's data: its 422, or its 400 with code `unknown_region`, `unknown_dataset` or `unknown_dynamic`. It answers 502 when the simulation service may have created the record but gave no usable answer: its 500, an answer lost after the request may have reached it, a proxy's 502 or 504 in its place, a 503 that cannot be read or that names only another record, any status the Public API does not expect (such as 200, 204 or 409, which the simulation service's route may answer after writing rows), or a created answer that cannot be read. For all but the last, the message asks the caller to submit again and says that this creates a second record if the first request went through. A created record that cannot be read back also answers 502, with its `report_id` or `simulation_id`. It answers 503, and the simulation service has created nothing, when the request was never sent (no connection made, no gateway token, or the simulation service not configured); when the simulation service answers a readable 503 naming no record, a 400 with any other code or none, a 400 or 422 that cannot be read, or 401, 403, 404, 405, 413 or 429, which are sent before its route runs; and when the v2 database is not configured or cannot be read for the checks. A readable 400's or 422's message gives the simulation service's code, when it has one, and its reason, but not its status. The message for any other answer gives the simulation service's status and code, as in `503 modal_call_refused`, but never its reason, since a 500's or 503's may be an exception's text; a code that isn't a fixed identifier (lower-case letters, digits and underscores, starting with a letter, at most 64 characters) is left out. A 503 for a record the service created and whose run it then failed gives that record's `report_id` or `simulation_id`. Saved reports and simulations now also take a detailed-save `report_id` or `simulation_id`, but not together with a v1 number.


## [5.41.1] - 2026-11-12

### Fixed

- Fix the live staging household parity checks: the US household's `income_tax` is on its tax unit, where `/calculate` expects it, and the checks wait longer than the candidate's 300 s request timeout for `/calculate-full`.


## [5.41.0] - 2026-11-12

### Added

- The admin user routes show each user's email and names from Auth0, read when an admin asks and never stored, and an email search finds users by their Auth0 email; it refuses text with `<` or `>`, and text that more than 200 Auth0 users match. The optional, read-only `AUTH0_USER_PROFILES_*` settings, which need `PUBLIC_API_AUTH_ISSUER`, configure it in staging and production.


## [5.40.0] - 2026-11-11

### Added

- Add `POST /v2/household-calculations`, which calculates a stored household through the simulation service after checking the country, the household and policy, the household's default year and the policy's parameters, and `GET /v2/household-calculations/{calculation_id}`, which reads the calculation's status, result and error. `/v2/model-catalog` now says whether each catalog version offers SPM settings, as `spm`.


## [5.39.1] - 2026-11-11

### Changed

- The release workflow's tests of the deployed staging and production candidates send the CI server credential, so they keep passing once the Public API requires one.


## [5.39.0] - 2026-11-10

### Added

- Admins can find signed-in v2 users by email, change their types and read each change at `/v2/admin/users`; routes can require a minimum user type; and `scripts/set_v2_user_type.py` sets a user's type by email.


## [5.38.0] - 2026-11-10

### Added

- Signed-in v2 users can be standard, author or admin users. `/v2/me` returns the type stored for each user, and signing in again never changes it.

### Changed

- Update the PolicyEngine bundle to 6.17.1.


## [5.37.2] - 2026-11-10

### Changed

- The v2 database now refuses a saved report or saved simulation that names a v2 report or simulation that doesn't exist, and won't delete a report or simulation that a saved item names.


## [5.37.1] - 2026-11-10

### Changed

- Cloud Armor's policy lets requests to the metadata and calculate paths that carry a well-formed bearer token skip the per-address limits, so the Public API's own server routes aren't throttled as a few Vercel addresses; the Public API refuses any such token that isn't valid.


## [5.37.0] - 2026-11-10

### Added

- The Public API has a setting, PUBLIC_API_SERVER_CREDENTIAL_REQUIRED, that refuses every request without a server credential with 401 before route matching, except GET and HEAD /health, GET /v2/openapi.json and CORS preflights. Deploys keep it switched off (0) unless the GitHub variable is 1.


## [5.36.0] - 2026-11-10

### Added

- The Public API checks the Auth0 server credential a request sends in Authorization: a client-credentials token from the Public API's own Auth0 tenant (PUBLIC_API_SERVER_AUTH_ISSUER), from a client listed in PUBLIC_API_SERVER_CLIENT_IDS; signed-in users' tokens keep their own issuer. A credential that fails validation gets 401 before any route runs, while requests that send none are still served, and each request records its caller.
- A PolicyEngine server whose credential the Public API accepts can act for a user on the signed-in user routes: it forwards the signed-in user's token in PolicyEngine-User-Authorization: Bearer, or a signed-out browser's PolicyEngine-Unauthenticated-User header, and the routes authenticate that user with the same checks as a direct request.


## [5.35.3] - 2026-11-09

### Changed

- `GET /<country_id>/household/<household_id>/policy/<policy_id>` accepts only IDs written as digits: an ID with a sign, a `_` digit separator or surrounding whitespace, such as `+58725` or `5_8725`, which the route used to read as a number, now gets a 404. Its error messages print the IDs as numbers, so `0003` appears as `3`.
- A v2 metadata request for a catalog version whose data catalog publication pruned now answers 404 instead of 503, with the same message and `Cache-Control: no-store`, and the OpenAPI document describes that 404. When the pruned version is the one the service runs, which a request without `policyengine_version` selects, it still answers 503, as does an unavailable catalog.

### Fixed

- A v1 household that fails to copy to v2 is now logged as `V1 household immediate copy failed` instead of `completed`, with the exception's type (`error_type`) and, for a translation failure, a fixed code naming the check that refused the household (`failure_reason`), which holds nothing from the household.
- A household or policy ID that is not a number, such as `current-law`, `58725.0` or a quoted `"58725"`, in `GET /<country_id>/household/<household_id>/policy/<policy_id>` gets a 404 instead of a 500 (or, for an unsupported country, instead of a 400).
- gunicorn's main process now writes an ERROR record through policyengine-observability when a signal ends a worker unexpectedly, such as an out-of-memory SIGKILL, naming the signal and the worker's process ID, so the daily telemetry error report counts worker kills. Workers that gunicorn or Cloud Run stops, or that exit with an exit code, write no such record.
- The annual and budget-window economy routes now answer 422, naming each parameter and period that simulations can't read, for a stored policy saved before new policies' period keys and values were checked, instead of starting a job that fails or replaying its failure as a 502. Nothing is submitted and the refusal is logged at WARNING, not ERROR. Policies that pass the checks are answered as before.
- `POST /<country_id>/calculate` and `POST /<country_id>/calculate-full` cache only successful responses, so a request after a failed calculation runs it again instead of getting the cached error for up to five minutes.


## [5.35.2] - 2026-11-09

### Changed

- A v2 deploy now fails when the simulation API's database roles, policyengine_v2_simulation_service and policyengine_v2_modal_worker, are missing, as it does for every other declared role; both exist in staging and production.


## [5.35.1] - 2026-11-09

### Changed

- API v2's database records each run of a simulation and of a report with the versions it used, keys every result to the run that produced it, and stores household calculation jobs for one household, one year and one policy. Result tables gain the economy output's fields that had no column.


## [5.35.0] - 2026-11-06

### Added

- Catalog publication now records when it last published each v2 catalog version (`tax_benefit_model_versions.catalog_last_published_at`) and, after it commits, prunes older versions: for each country it keeps the installed PolicyEngine.py version and the two most recently published others, and deletes the current-law parameter values, parameter tree rows and parameter search file of at most two other stored versions per run, oldest first, recording when in `catalog_values_pruned_at` and reporting what it deleted, how many versions are left, and any failure, in its evidence. Publishing a pruned version again restores those rows identically from the installed packages. For a pruned version, `/v2/parameter-values`, `/v2/parameter-values/{value_id}`, `/v2/parameters/children`, `/v2/parameters/search-file`, `/v2/model-catalog/variables` and `/v2/model-catalog/parameters` return 503 with `Cache-Control: no-store`; the other metadata routes answer as before.

### Changed

- Update the PolicyEngine bundle to 6.16.0.


## [5.34.0] - 2026-11-06

### Added

- Added git hooks, turned on by `make install`, that run `make quality` before each `git commit` and each merge commit in every worktree of the clone, and stop the commit when the working tree holds changes the commit doesn't, when a check fails, when ruff's fixes still need staging, or when `uv` or the dev environment is missing.


## [5.33.0] - 2026-11-06

### Added

- Added `make quality`, which applies ruff's fixes and then runs every quality check (`uv lock --check`, ruff, Import Linter, mypy and the quality guards); pull request CI now runs the same command in one job and fails if the fixes changed a file.

### Changed

- Catalog publication gives an already-stored catalog version the time-period options (`metadata_time_periods`) of the catalog it stages, instead of failing when they differ, prints a warning naming the country, the version and both lists, and reports them under `updated_time_periods` in its evidence. Every other column and table must still match.

### Removed

- Remove `household_options` from the `/{country}/metadata` response, added in 5.22.0. No client read it, and household and society-wide calculations will offer the same years, from `economy_options.time_period`.
- US 2022 and 2023 are no longer offered for society-wide calculations: `economy_options.time_period` in `/us/metadata` and the v2 catalog list US 2024 to 2035, and the UK years are 2024 to 2032 in both, each defined once in `policyengine_api/economy_years.py`. A society-wide request for a year outside its country's years (an annual `time_period`, or a budget window's `start_year`) returns 400 with the code `DATASET_YEAR_UNAVAILABLE` in `errors`, even when a result for that year is stored. Household calculations are unchanged.


## [5.32.1] - 2026-11-05

### Changed

- Update the PolicyEngine bundle to 6.12.1.


## [5.32.0] - 2026-11-05

### Added

- Pull requests must now cover at least 80% of the lines they change in `policyengine_api/` with the unit and integration tests together, checked by a new diff-cover job that `CI complete` needs.

### Changed

- Codecov now measures the unit tests on master too, from the release tests on each release commit and its merge commit, and tells unit and integration coverage apart with flags it carries forward, so most pull requests' coverage is compared with a base that measured the same tests; a failed upload on master fails the run without stopping the release.

### Fixed

- Reject an exception from the API v2 file-layer check that has no expires date, sets `category`, `removal` or `match`, names a module in a `database_connectors` package, or gives a path other than the one `git ls-files` lists, and say in the fix message where each layer name must sit.


## [5.31.0] - 2026-11-05

### Added

- Registered a rule, checked by a new quality guard, that every `noqa` and `type: ignore` comment names its codes and gives a reason, as `# noqa: CODE  # reason`; the 29 suppressions without a reason today are listed in a baseline that may only shrink.
- Registered a rule, checked by a new quality guard, that every test function checks something: an `assert`, `pytest.raises` or another check, directly or through a helper; the 21 tests that check nothing today are listed in a baseline that may only shrink.


## [5.30.0] - 2026-11-05

### Added

- A `DELETE` on an annual economy URL, with the GET's query, removes the stored failure the GET answers from once it is at least 10 seconds old, so the next GET starts a new run, and a failed GET's 502 says when in `delete_after_seconds`.


## [5.29.0] - 2026-11-05

### Added

- Check that every API v2 route and service file is named after its layer, and that v2 route modules open no session and build no SQL, services construct no SQL, connectors never open, commit, roll back or close a session, session modules do no data access, and validators, transformations and types make no session calls, in a new v2-layers quality guard. Eight v2 modules are renamed to fit (for example `fastapi_routes/v2/errors.py` is now `errors_support.py`).

### Changed

- Catalog publication reads regions from the Public API's checked-in reference files, one per country, instead of PolicyEngine.py's region registry. Each region takes its dataset from the certified data release and a row filter from a scoping rule: state_fips or congressional_district_geoid for US states and districts, the UK region column for UK nations, and constituency_code_oa or la_code_oa on the local-area dataset the release routes UK constituencies and local authorities to. The UK now publishes 1,016 regions, with 650 constituencies and 361 local authorities (including Ards and North Down) by ONS code and Northern Ireland as country/northern_ireland; the national regions are "United States" and "United Kingdom". US places are listed in the reference file but left out of the catalog until they can run, and the publication evidence counts them. Before it publishes a catalog version that is not stored yet, the publication command reads the HDF5 metadata of the certified datasets the filters use, from Hugging Face at their pinned revisions, and stops if a filter's column is missing; the seed workflow's publication step receives the UK data read token as HUGGING_FACE_TOKEN for this. A catalog version that is already stored keeps the regions it was published with, so region file changes take effect in the next catalog version; republishing it logs the difference in region rows instead of failing, its evidence counts the stored regions and lists the kept version under kept_regions, and every other table must still match.


## [5.28.0] - 2026-11-05

### Added

- Registered a rule, checked by a new quality guard that runs deptry on `policyengine_api`, that `pyproject.toml` declares every distribution the package imports and no runtime dependency it never imports; the 16 findings today are listed in a baseline that may only shrink, and gunicorn, uvicorn and pymysql, which the application loads by name, are registered exceptions.


## [5.27.1] - 2026-11-05

### Fixed

- A read-only request to the simulation service whose connection breaks is sent once more on a new connection, with timeouts of at most 10 seconds. The economy routes answer 502, not 400 or 500, when a request still gets no response, except for the check of whether a finished stored impact is out of date, which then answers from the stored impact. Each request to the simulation service, and each v1 database connect, invalidation, close and error, is recorded with its connection's socket details. The database access check's exceptions now live in rules/registry.toml, and Ruff no longer lints or formats the Alembic revisions.


## [5.27.0] - 2026-11-05

### Added

- Check the v2 import architecture with Import Linter in the quality-guards CI job: v2 routes, services and data import each other in one direction only, v2 validators, transformations and types reach no database code except the table models, v2 routes import no connector or session module, types and transformations import no validators, and connectors import no other connector. Today's exceptions are listed as shrink-only baselines.


## [5.26.0] - 2026-11-04

### Added

- PATCH /v2/user-policies/{id} accepts policy_id and PATCH /v2/user-households/{id} accepts household_id, so a saved policy or household can point at another v2 record in its country while keeping its ID, name and creation time. Supplied alone, the v2 reference clears the v1 reference (legacy_policy_id or legacy_household_id); supplied with it, both are stored, and the v2 reference must be the v2 copy of that v1 record when one exists. Unknown, other-country and conflicting records are refused as on creation, and saved policies maintained by the v1 saved-policy mirror still return 409.

### Changed

- Split the v2 catalog version selection into `catalog_selection_validation`, which loads no database code, and `catalog_selection_reads`, which holds the one catalog query, and stop the `policyengine_api.data.v2.catalog` package importing its extraction module when it loads. Importing a v2 validators, transformations or types module no longer loads SQLAlchemy unless that module imports the table models itself.


## [5.25.0] - 2026-11-04

### Added

- Check that every pull request description starts with `Fixes #N` for an open issue in this repository, and start automated PolicyEngine bundle-update pull requests with that line.


## [5.24.0] - 2026-11-04

### Added

- A failed economy calculation's 502 body now has `retry_after_seconds`: the longest time the Public API keeps returning the stored failure before a request starts a new run, read from the cache's own expiry of the stored failure and its lookup index, or null when no failure is stored or its lifetime cannot be read.


## [5.23.1] - 2026-11-04

### Fixed

- Release runs tag each release commit with its version again. The tag step read the version from the removed `setup.py` and ignored the failure, so no tag was created after 3.34.3; it now reads `pyproject.toml`, pushes only the release tag, and fails if the version is missing or the tag already names another commit.


## [5.23.0] - 2026-11-03

### Added

- Catalog publication writes a parameter search file for each catalog version it publishes into a new table, parameter_search_files, built from the installed packages' catalog: every parameter a reform can change with its path, stored label, unit, description and whether a draft can edit its current-law value (with the dates from which that changes), the stored labels of the other parameters under gov, and gov and every labelled node under it, as gzip-compressed JSON with its SHA-256. A new route, /v2/parameters/search-file, serves a version's file with a strong ETag, 304 revalidation and long-lived caching for a named version, as gzip to clients that accept it. Publication writes a file for each catalog format 2 version it publishes or runs with installed, so a version stored before catalog format 2, or stored before search files existed and not installed since, has none and returns 503 with a message naming it.

### Fixed

- Responses are gzip-compressed according to the qualities in Accept-Encoding instead of a search for the text "gzip": a client that refuses gzip (for example gzip;q=0) now receives an uncompressed response, and `Accept-Encoding: *` or a differently cased value such as GZIP now receives gzip, where both used to receive an uncompressed response.


## [5.22.0] - 2026-11-03

### Added

- Add `household_options.time_period` to the `/{country}/metadata` response: the years offered for household calculations, in the shape of `economy_options.time_period`. The US years are the years the certified SPM forecast covers, up to the last year of the CPI-U parameter; the UK years follow the rule for the UK society-wide years. `economy_options` is unchanged.
- A `breakdown=local_areas` result of `GET /{country_id}/economy/{policy_id}/over/{baseline_policy_id}` carries `constituency_withheld_codes` and `local_authority_withheld_codes` unchanged from the simulation API, and the SPM guide documents them: the sorted ONS codes of each level's areas that the run estimated but disclosure control withheld, `[]` when none were, and null or absent when the result doesn't report them.
- Catalog publication writes parameter trees into a new table, parameter_tree_children, built from the installed packages' catalog records for each version: one row per node and parameter under its parent's path, with its label, its position among its siblings, its direct child counts, and whether a reform can change it. A bracket schedule is one node whose children are its brackets, labelled "Bracket 1", "Bracket 2" and so on, and labels take the form the app's v3 workspace shows, with a path without a stored label getting one made from the last part of its name. Publication writes the tree of each version it publishes, and of the installed version when an earlier release stored it with catalog format 2 but without one; its evidence lists them. Other stored versions, and an installed version stored before catalog format 2, have no tree.

### Changed

- The Cloud SQL migration and household mirror-event workflows install their dependencies from uv.lock and run their scripts through uv run --frozen, instead of an unlocked pip install.
- /v2/parameters/children reads one level of the stored parameter tree with one indexed read. A bracket schedule is now listed as one node whose children are its brackets, instead of its brackets appearing beside its parent's groups under their raw names, and every child carries its label in the form the app's v3 workspace shows: the stored label with underscores as spaces and its first letter upper-cased, or one made from the last part of its name. A label PolicyEngine.py made for a bracket field or breakdown parameter without one of its own, such as "Standard deduction (Single)", is shown by the last part of its name, as v3 shows it today. reform_changeable=true lists only the children a reform can change, sorted by label, with child counts that count only those, following the rules of the tree the app's v3 workspace builds. The route now reads its query through the shared strict models, so unknown or repeated parameters, an unsupported country and a malformed policyengine_version return 422 (an unsupported country and a malformed version returned 400 before), and a catalog version without a tree returns 503 with a message naming the version.

### Fixed

- UK `breakdown=local_areas` results cached before the simulation API listed each level's withheld area codes (`constituency_withheld_codes` and `local_authority_withheld_codes`) are no longer served: a breakdown request's options hash now includes `breakdown_schema=2`, so the next request computes the breakdown again. Hashes and cached results of requests without a breakdown are unchanged.


## [5.21.0] - 2026-11-03

### Changed

- Pull requests and deploys now fail unless the installed PolicyEngine.py version is the latest one the simulation API has published. The check no longer compares the simulation API's US and UK routes, and runs on every pull request.

### Removed

- API v2's `constituency_impacts` and `local_authority_impacts` tables no longer have the `x` and `y` hex-map position columns; v2 Alembic revision `e86f19a6c4da` drops them. Nothing read or wrote these tables, and the app draws its maps from its own layout files.


## [5.20.0] - 2026-11-03

### Added

- Every successful v2 metadata response carries a strong ETag (a hash of its body) and a public Cache-Control lifetime: a day when the request names its catalog with policyengine_version, five minutes for the running version, and never past the UTC midnight after the request for current parameter values (current=true). A request whose If-None-Match names the ETag gets 304 with no body. These responses and their 304s carry Vary: Origin, Accept-Encoding, each value once, and browser scripts can read the ETag.
  GET /v2/model-catalog returns only the small parts of one catalog version (model, model version, entities, basic inputs, regions, logical input datasets and economy choices, which are empty lists for a catalog without regions) and names the selected PolicyEngine.py version, so a client can request every other part for that exact version.
  GET /v2/model-catalog/variables returns every variable of a catalog version in one response, with the catalog format 2 fields (input and hidden-input flags, module, the parameter path an adds or subtracts list comes from, enum labels, unit and definition period), and the current-law values by date of each parameter such a list comes from. GET /v2/variables pages carry the same variable fields.
  GET /v2/model-catalog/parameters fetches up to 100 parameters of a catalog version by name in one request, each with its economy and household flags and its current-law values by date, plus the stored labels of their ancestor nodes for breadcrumbs and the requested names the version lacks. /v2/parameters pages and details carry the economy and household flags.
  Each API process keeps the serialized /v2/model-catalog and /v2/model-catalog/variables bodies and their ETags once built (up to eight route, country and version combinations), so only the first successful request per process reads them from the database; requests arriving during that read receive its outcome.

### Changed

- The UK metadata's constituency and local-authority region options, and the economy region check that accepts them, read the area lists packaged with .py, without importing .py, and the Public API's own copies of those lists are removed; the region options and the regions the check accepts are unchanged.
- Every v2 metadata route reads its query through the shared query models, so unknown or repeated parameters, a missing or unsupported country_id and a malformed policyengine_version return 422 before any read (unsupported countries and malformed versions returned 400 before, and unknown parameters were ignored). /v2/parameters accepts repeated name keys and /v2/parameter-values repeated parameter_name keys to page only those parameters.

### Fixed

- v2 metadata reads run in autocommit sessions on the shared pool, and each process keeps the catalog versions it has selected. A request that makes one read for a version the process has already selected, such as a page of parameters or one parameter's values, now sends two statements to the database (the pool's liveness check and the read) instead of five; each further read in a request adds one statement.


## [5.19.1] - 2026-11-03

### Changed

- A failed US state economy job (`region=state/...`) now keeps its error for two minutes instead of 30 days, and the error message says when the state can be requested again; the next request after that submits a new job. Failed US national, congressional district and place jobs, UK national jobs and typed SPM failures are still kept for 30 days.


## [5.19.0] - 2026-11-03

### Added

- Catalog format 2 stores the metadata the app's v3 workspace reads, taken only from PolicyEngine.py's public records: each model version's entities and basic inputs; each variable's input and hidden-input flags, module, the parameter path its adds or subtracts names, its enum values' labels, its unit and its definition period; each parameter's economy and household flags. Bracket schedules are stored as parameter nodes with their stored label. A generated revision adds the columns as nullable, so catalog versions published earlier keep them empty and are compared without them when republished. An opt-in parity test, which CI does not run, compares every new field for the US and the UK with /{country}/metadata. Each country's default dataset now comes from the installed PolicyEngine.py release's manifest; the Public API no longer fixes its own (populace_us_2024 and microcosm_uk_2024_25), and publication stops if the release names no default or gives the national region another dataset.

### Changed

- Update the PolicyEngine bundle to 6.12.0.


## [5.18.1] - 2026-11-02

### Changed

- Update the PolicyEngine bundle to 6.12.0.


## [5.18.0] - 2026-11-02

### Changed

- `/health` now answers 503 `{"status": "not_ready"}` until the startup warmup has finished and while the runtime configuration is invalid, and 200 `{"status": "healthy"}` after. The Cloud Run startup probe and the deployment health checks poll it instead of `/readiness-check`, and `/liveness-check` and `/readiness-check` are removed.

### Removed

- Removed the routes that only legacy.policyengine.org or the API documentation used: the v1 saved-policy routes (`/{country_id}/user-policy`), the user-profile routes (`/{country_id}/user-profile`), the policy search (`GET /{country_id}/policies`), the recent-simulations list (`GET /simulations`), the `GET /` landing page and `GET /specification`; `/v2/openapi.json` documents the v2 resources.
  Stopped serving Canada (`ca`), Nigeria (`ng`) and Israel (`il`): requests for them now get the unknown-country 400 response, and `policyengine_canada`, `policyengine-ng` and `policyengine-il` are no longer installed.


## [5.17.1] - 2026-11-02

### Changed

- Pull requests run the test suite in the release run's six shards, check that each test ran in exactly one, and send Codecov the six shards' coverage in one upload.


## [5.17.0] - 2026-11-02

### Added

- Each release now checks, in its staging and production model-version alignment jobs, that the environment's simulation URL is served by that environment's own Simulation Entrypoint service, and fails otherwise; staging must call the staging simulation service, and production the production one.

### Changed

- CI no longer loads the complete installed PolicyEngine.py catalog. The cross-database integration tests publish a few parameter folders of the installed US and UK models, and a small catalog of edge-case values, and check that every value comes back from PostgreSQL unchanged.


## [5.16.1] - 2026-10-30

### Changed

- Unit tests check that a household calculation without axes returns an enum variable as its member name and a string variable as a plain string.

### Fixed

- Creating a new policy now returns a 400 that names every period key and value in `data` that simulations cannot read: a period key must be a date (`YYYY-MM-DD`) or a date range (`YYYY-MM-DD.YYYY-MM-DD`), and a value a finite number, a boolean, null, a list, or the string `"Infinity"` or `"-Infinity"`. The same 400 also lists any paths that are not parameters; re-saving a policy identical to a stored one still returns it.


## [5.16.0] - 2026-10-30

### Added

- Added `GET /v2/countries`, which lists every row of the countries table: each served country's ID and whether it supports household and society-wide calculations.
- The Public API refuses to start when the v2 `countries` table and its country list in code name different countries, or when the table or the privilege to read it is missing. The check runs on Cloud Run and wherever a v2 runtime database is configured; when it cannot query the table, it logs why and startup continues.
- Added a v2 `countries` table that records, for each country the Public API serves, whether it supports household and society-wide calculations. Its revision lists the US and the UK, both with both. Users' primary country and the country of every v2 household, policy and user association now reference this table instead of a fixed US-and-UK check.

### Fixed

- The Artifact Registry image cleanup that runs after a production deploy now fails, and logs the gcloud error for each image it could not delete, instead of reporting success when it lists or deletes nothing.
- Release test shards no longer split, or replace the report of, a pytest run that a test starts in its own process; that made the first release run with the split test suite fail.


## [5.15.2] - 2026-10-30

### Changed

- The UK metadata now offers Northern Ireland as `country/northern_ireland`, the code .py's UK region registry uses, instead of `country/ni`. Because the UK economy region check accepts the countries the metadata offers, `country/ni` now gets the same HTTP 400 as any other unknown UK region, and the Public API no longer rewrites it to `country/northern_ireland` before submitting a simulation. Requests for `country/northern_ireland`, including local-area breakdowns, are sent and cached under that code.
- The release run upgrades the v1 Cloud SQL schema and seeds the v2 database side by side, in staging and in production, instead of one after the other; each Cloud Run candidate deploy still waits for both.
- The release run splits its test suite across six runners and checks that each test ran exactly once, and skips lint, the quality guards, both Alembic checks and the cross-database integration tests when the release commit changes only release files and its merge run passed them; the staging deploy starts about 10 minutes sooner.

### Fixed

- UK economy requests now answer 400 for a region the simulation service can't resolve, such as `constituency`, `parliamentary_constituency` or `constituency/all`, with a message that names the region and the accepted forms. The annual and budget-window routes, including local-area breakdowns, check the region before they store anything or submit a simulation. Before, such a request was submitted, failed in the simulation service, and its stored result stayed `computing`. The check uses the regions the UK metadata offers, read once per process, with the simulation service's normalisation, so area names, lower-case GSS codes and bare country names keep working. Constituencies and local authorities are accepted only when the installed bundle's `regional_release_kind` is `local_area`, as in .py's UK region registry, and tests keep the constituency and local-authority lists equal to the ones packaged with .py. `country/ni` is still accepted and sent as `country/northern_ireland`. US requests are unchanged.
- Creating a new policy now returns a 400 that lists every key in `data` that is not a parameter in the country model, such as an unknown path or a parameter group; re-saving a policy identical to a stored one still returns it. Household calculations now refuse parameter groups with their existing 400 instead of failing with a 500.


## [5.15.1] - 2026-10-29

### Changed

- Unit tests check every canonical SPM case through the household routes with stand-in simulations, and two integration tests check the installed US model, so the pull request and release test suites no longer run the model for each combination of settings.


## [5.15.0] - 2026-10-29

### Added

- The v2 policy routes (`GET /v2/policies/{policy_id}`, `GET /v2/policies` and `POST /v2/policies`) now return `missing_parameters` with each policy: the parameter paths it sets that the catalog of the running PolicyEngine.py version no longer has, or null when that catalog is not published. `GET /{country}/policy/{policy_id}` returns the same field, checked against the country model the Public API runs; it reads nothing from Supabase.

### Changed

- The live staging tests in a release run each get their own pytest worker, so the step takes about as long as the longest test instead of the tests on the busier of two workers.
- The release run's test suite runs in its own job, beside the checks and the staging database jobs, so the staging Cloud Run deploy starts about 17 minutes sooner; the deploy still waits for the tests to pass.

### Fixed

- A household calculation whose axes policyengine-core cannot expand, such as an axis with no `max` or with a null or non-numeric `min`, `max` or `count`, now returns 400 instead of a 500. This covers `/calculate`, `/calculate-full` and a stored household calculated under a stored policy. Each problem is listed in `errors` with the type `household_axis`, and the message names the axis and the field.
- Dual-write now copies a v1 policy to v2 whatever country package version it was saved under, as long as every parameter it sets exists in the running catalog. Before, every policy saved under an older release was refused, which included each `POST /{country}/policy` that matched an existing policy. A v1 policy that already has a v2 copy now returns that copy without being translated again, so writing it again after a PolicyEngine.py or country package upgrade no longer fails. Each failed policy or saved-policy copy now logs a fixed `failure_reason` next to its `failure_category`, such as `missing_parameters`.


## [5.14.3] - 2026-10-29

### Fixed

- An economy request, annual or budget window, that names a policy its country does not have, such as US policy 98557 on a UK route, now returns 404 with a message such as "Policy #98557 not found." instead of a 500. When both policies are missing, the message names both. The service loads both policies before it claims the submission or submits a simulation job, so the request leaves nothing in the shared cache.


## [5.14.2] - 2026-10-29

### Changed

- Update the PolicyEngine bundle to 6.11.1.

### Fixed

- The changelog fragment check on pull requests accepts only fragments the release reads: the pull request must add a non-empty file directly in `changelog.d/`, named `<name>.<type>.md` with one of the types in `[tool.towncrier]`. Fragments other pull requests left on master no longer count, and the version bump and Towncrier stop at any file in `changelog.d/` they can't read instead of leaving it out.


## [5.14.1] - 2026-10-29

### Fixed

- The daily telemetry error report counts a failed simulation worker or coordinator in its original exception's group. The simulation service also records each such failure as a redacted copy of class `Stage12FailureCause`, which carries the original's traceback and often its timestamp, and the report could choose either record, splitting one cause across two groups and two issues. The copy now ranks after the original exception, and is used only when the failure has no other exception.


## [5.14.0] - 2026-10-28

### Added

- `GET /deployment` reports the policyengine.py version the API serves and when it went live; the candidate deploy keeps that date across redeploys of the same version.

### Fixed

- A society-wide (economy) calculation for a year the simulation service's model cannot project its dataset to, such as a UK year after 2032, now returns 400 with the code `DATASET_YEAR_UNAVAILABLE` and a readable message such as "UK results are available for 2024 to 2032", instead of a 502. The failure is stored and replayed as a typed error, like the SPM input errors. The UK years in the country metadata now run to the last year the installed policyengine-uk projects its dataset to (2032), instead of stopping at 2030.


## [5.13.3] - 2026-10-27

### Changed

- The daily telemetry error report now identifies each stack frame in an exception's fingerprint by its function name, without leading underscores, instead of its module path and function name (fingerprint algorithm 2), so moving a function to another module no longer opens a duplicate issue. Every error group gets a new fingerprint: issues opened under algorithm 1 are no longer updated or reopened, and a group that still fails opens a new issue.


## [5.13.2] - 2026-10-27

### Fixed

- Cloud SQL connections now set MySQL's `CLIENT_FOUND_ROWS` flag, so an UPDATE reports the rows it matched rather than the rows whose values changed. Without it, SQLAlchemy raised `StaleDataError` when the ORM wrote values a row already held, which failed report saves (`PATCH /<country_id>/report`) with a 500.


## [5.13.1] - 2026-10-27

### Changed

- Enforced the file-length rule now that no Python file is over its limit, deleted its empty baseline, and registered it in the metric tier, the tier for a number crossing a threshold.

### Fixed

- The daily telemetry error issues compute the error rate only from failures on route templates, leaving out placeholder routes such as `<unmatched>`, and show n/a with the counts instead of a rate above 100% when more requests failed than were logged as completed.
- The daily telemetry error report gives the same error groups, counts and issues for the same log records whatever order BigQuery returns them in: records that tie on preference or time are now ordered by their own values.


## [5.13.0] - 2026-10-27

### Added

- A daily workflow reports the previous day's production error groups from the central telemetry logs as GitHub issues, with production and staging counts and no error messages or stack text.

### Changed

- Split the Cloud Run deployment script tests into files under the file-length limit, without changing any test.
- Split the FastAPI route dependencies and the v2 catalog extractor into modules under the file-length limit, without changing behaviour, import paths or the OpenAPI documents.
- Split the economy service and its tests into modules under the file-length limit, without changing behaviour or import paths.

### Fixed

- Split the report output service into modules under the file-length limit, without changing behaviour or import paths, so the file-length check passes on master again.


## [5.12.0] - 2026-10-27

### Added

- Registered a rule, checked by a new quality guard, that a Python file has at most 800 lines, or 1,500 for test code; Alembic revisions are not measured, and the five files over their limit today are listed in a baseline that may only shrink.

### Fixed

- `PATCH /{country_id}/report` with a report ID stored under an outdated cache version now updates the current report that `GET /{country_id}/report/{id}` serves for that ID, so a recomputed report no longer stays pending.


## [5.11.0] - 2026-10-27

### Added

- Registered rules, checked by a new quality guard, that every project has a committed `uv.lock` checked in pull request CI, that every install and test command uses `uv.lock` unless it is a registered exception, and that a scheduled workflow relocks `uv.lock`.


## [5.10.2] - 2026-10-27

### Changed

- Added a daily workflow that relocks uv.lock, holding the PolicyEngine bundle and the packages it pins, and opens or updates a pull request with the version changes.


## [5.10.1] - 2026-10-26

### Changed

- CI test jobs and the Make install and test targets install from `uv.lock` with `uv sync --frozen --extra dev` and run tests through `uv run --frozen` on Python 3.12, so tests use the same dependency versions as the Cloud Run image.


## [5.10.0] - 2026-10-26

### Added

- Added an enforced rule (api.data.sqlalchemy-and-alembic-only): code connects to relational databases only through SQLAlchemy engines, connections and sessions, and changes persistent schema only through Alembic revisions. A unit test parses non-test code and fails on direct database-driver imports, driver-connection access, create_all, drop_all, table create or drop calls, Alembic operations outside migrations/, and schema-changing SQL text, allowing only the COPY step and the temporary staging tables in catalog publication staging. Application behaviour is unchanged.


## [5.9.0] - 2026-10-26

### Added

- Added weighted-microdata rules to the registry, proven on the Simulation API's #767 household count: code in the package never aggregates a weight column as a value, never reads raw values from weighted microdata outside a designated module, and never reduces an unweighted label series. No current code uses microdata, so all three start enforced with no findings. A doc-only rule records that weights, values, labels and counts each allow different operations.


## [5.8.0] - 2026-10-23

### Added

- The annual economy route accepts `breakdown=local_areas`, which requests the UK constituency and local-authority impacts in a run separate from the national result. It is accepted only for the UK, with region `uk` or one UK country (`country/england`, `country/scotland`, `country/wales`, `country/ni`, or `country/northern_ireland`, the code .py uses), and not with `target=cliff`; other requests return 400. The option gets its own options hash and cached result, and is sent to the simulation API only when set, so requests without it are unchanged. If the simulation API refuses a breakdown with 400 or 422, the route returns 502 with the reason instead of a generic 500. A breakdown job that fails, or that completes without `kind: "local_areas"`, returns 502; its error is kept for two minutes instead of 30 days, and after that the next request submits a new job.

### Changed

- With .py 6.10.0, the UK default dataset is `microcosm_uk_2024_25`: the v2 catalog extractor accepts it as the reviewed UK default, and the metadata labels it "Microcosm", as it does the US Microcosm dataset, instead of the generic "Certified dataset". When the simulation API refuses a budget-window submission with a request-validation (422) body, the error message now names each field and its problem (for example `body.window_size: Input should be less than or equal to 75`) instead of quoting the raw error list, as breakdown refusals do.
- After the .py 6.10.0 update, UK national and country economy results (`region=uk` or `country/*`) no longer include `constituency_impact` or `local_authority_impact`, because .py runs them on a national dataset with no area codes. Clients get those impacts with a separate request that adds `breakdown=local_areas`.
- Update the PolicyEngine bundle to 6.10.0.

### Fixed

- UK economy requests for Northern Ireland (`country/ni` in the Public API metadata) now send `country/northern_ireland`, the name .py's UK region registry uses, to the simulation API. The cached result keeps the `country/ni` region. The v2 catalog gives UK constituency and local-authority regions the local-area dataset .py 6.10.0 routes them to (`microcosm_uk_2024_25_dense`) and lists that dataset, instead of the national file, which has no area codes. The UK metadata now offers Ards and North Down (`N09000011`), the 11th Northern Ireland district, which the local-authority list lacked, so it lists 361 local authorities. The four unitary authorities created in April 2023 (Cumberland, Westmorland and Furness, North Yorkshire and Somerset) now have their own hex positions instead of the shared (0, 0) placeholder. The list's codes, names and positions now match .py 6.10.0's packaged 2023 list.


## [5.7.1] - 2026-10-23

### Fixed

- Raised the economy result cache schema version from 3 to 4, so economy results cached while the simulation API returned decile and UK wealth decile relative changes as percentages (x100) instead of fractions are no longer served, and are recomputed on the next request. Budget-window results share this cache version, so they are recomputed too.


## [5.7.0] - 2026-10-22

### Removed

- Removed the unused economy comparison module (`policyengine_api/services/economy_comparison.py`) with its tests and snapshot data. Nothing has called it since the Public API stopped falling back to its own society-wide simulations (#2569); the route-boundary rule now covers the calculation route alone.


## [5.6.4] - 2026-10-21

### Changed

- Selected every ruff rule (ALL) now that each rule family passes, ignoring only COM812 and ISC001, which conflict with ruff format, and D203 and D213, which conflict with the kept D211 and D212; the ruff-lint rule in the registry now names ALL, and published schemas and the HTTP API are unchanged.
- Refactored the rest of the application under ruff's complexity rules (C901, PLR): the ASGI shell, Flask migration logging, household and policy routes, v1 and v2 household translation and validation, saved-policy mirrors, catalog extraction and the metadata layers are split into named steps, related arguments travel as small value objects, and magic numbers are named, with characterization tests pinning the behaviour first; responses, error messages, logs and published schemas are unchanged.
- Refactored the tests, the repository scripts and the rules tool under ruff's complexity rules (C901, PLR): long tests and script functions are split into named steps or helpers, related arguments travel as small value objects, and magic numbers are named, with characterization tests pinning the scripts' and rules tool's behaviour first; command output, test coverage and published schemas are unchanged.

### Fixed

- Stop trusting the compromised eMudhra (emSign) intermediate certificate authorities: upgrade certifi to 2026.10.19, refresh the Cloud Run image's operating-system CA bundle and point gRPC clients at it instead of the CA list bundled in grpcio, and raise uv to 0.13.4 and the observability collector image to 0.163.1.


## [5.6.3] - 2026-10-21

### Changed

- Refactored the economy comparison and service, the reform-impact and budget-window caches, the SPM and worker-SPM modules and the household calculation service under ruff's complexity rules (C901, PLR): long functions are split into named steps, related arguments travel as small value objects, and magic numbers are named, with characterization tests pinning the behaviour first; responses, cache keys, stored records and published schemas are unchanged.


## [5.6.2] - 2026-10-21

### Changed

- Enabled ruff's argument, idiom and pytest-style rules (ARG, ASYNC, B, C4, FBT, PD, PERF, PGH, PLW, PT, PTH, RUF, SIM): unused arguments are removed, underscored or explained (test stand-ins that mirror a real signature take ARG001, ARG002 and ARG005 as file-level test exceptions instead), tests request side-effect fixtures with usefixtures and match the exception messages they expect, boolean options of internal helpers are keyword-only, and re-raised errors keep their cause; published schemas and the HTTP API are unchanged, and the shared rules tool's unittest tests are exempt from pytest-style rules.


## [5.6.1] - 2026-10-21

### Changed

- Unhandled exceptions in Flask routes are now recorded in telemetry with their exception type and stack, on an exception record and on the request's completion record, so error reports can group them. This requires policyengine-observability 3.0.3.
- Enabled ruff's structure and import rules (INP, PLC, SLF, N, A, FAST, E): long lines are wrapped, FastAPI dependencies are declared with Annotated, deferred imports that avoid heavy loads, cycles or import-time I/O carry a reason unless the module is in ruff's banned-module-level-imports allowlist of lazily loaded modules (policyengine, spm_calculator, the v2 database, session and services modules, Auth0 Management and the Google Secret Manager client, which TID253 keeps out of module-level imports), and directories without an __init__.py on purpose are declared to ruff as namespace packages; tests are also exempt from SLF001, INP001, PLC0415 and N802, and .github scripts from N999. Three private-member reads now use public names: the in-memory cache's operation_lock, SimulationService.ensure_simulation_dual_write_state and constants.get_bundle_manifest(). Published schemas and the HTTP API are unchanged.


## [5.6.0] - 2026-10-20

### Added

- Declare the v2 database roles' table privileges in the repository (`policyengine_api/data/v2/privileges.py`), grant them after every v2 schema upgrade and check them before each deploy with `scripts/reconcile_v2_privileges.py`, and run the cross-database integration tests as those roles instead of the database superuser.

### Fixed

- The first deploy grants the Public API's production runtime role the privileges its v2 code needs and production lacked: INSERT on `policies`, `households` and `parameter_values`, and INSERT and UPDATE on `legacy_policy_mappings` and `legacy_household_mappings`. It also records in the repository the SELECT grants applied by hand to fix failed reform saves (#3977).


## [5.5.8] - 2026-10-20

### Changed

- Dual-write no longer fails the request when a copy to v2 fails. With `DB_WRITE_POLICY` or `DB_WRITE_HOUSEHOLD` set to `dual_write`, a policy, saved-policy or household write that commits to Cloud SQL now returns its normal response even if the copy to Supabase fails, including when the v2 catalog cannot translate the policy. The failure is logged with its existing metric and failure category, saved-policy and household events stay pending, and the same response is returned as with `cloud_sql`. Previously such failures returned HTTP 503.


## [5.5.7] - 2026-10-20

### Changed

- Enabled ruff's security, logging and debugging rules (S, T20, LOG, G, DTZ, ERA, TD, FIX, EXE): type-narrowing asserts became explicit checks, command-line scripts keep their printed output with reasons, commented-out code and TODO markers are gone, the remaining best-effort telemetry calls use a commented contextlib.suppress block, and every other deliberate exception carries a reasoned suppression; error responses and published schemas are unchanged. The unused GPT-4 dashboard experiment is removed, and a doc-only rule (api.process.agents-suppress-as-last-resort) has agents suppress a ruff finding only when no code change or ruff setting removes it, and list each new suppression in the PR description.

### Fixed

- Removed the debug prints from the country validator and the report output and simulation routes, so requests no longer write context-free lines to stdout.


## [5.5.6] - 2026-10-19

### Changed

- Enabled ruff's exception rules (TRY, EM, BLE): exception messages are built before the raise, raises inside try blocks moved into helpers, the v1 services raise typed exceptions, best-effort telemetry and logging calls use a commented contextlib.suppress block, and every other deliberate catch-all carries a reasoned suppression. Period parsing and the simulation health probe now catch only the errors they expect, and a non-object .py bundle manifest raises TypeError. Error responses and message text are unchanged, except that a non-HTTP failure in the simulation health probe now gets the route's existing 503 for a client failure.


## [5.5.5] - 2026-10-19

### Changed

- Update the PolicyEngine bundle to 6.7.5. US state and congressional-district regions use the ACS-local Populace dataset again, on the PolicyEngine/microcosm#1263 rebuild (PolicyEngine/policyengine.py#649).


## [5.5.4] - 2026-10-19

### Changed

- Enabled ruff's docstring rules (D) and documented every module, class and function outside tests; published models and routes now carry these descriptions in their JSON schema and OpenAPI, with no structural schema change.


## [5.5.3] - 2026-10-16

### Changed

- Enabled ruff's annotation rules (ANN) and annotated every function outside tests; test files are exempt from ANN, missing docstrings, magic numbers and bare-assert rules. The runtime-annotation guard now resolves each model's bases through its module's imports, as ruff does, so a base imported through a re-export is caught.
- Partners who still send the UK input `uc_has_limited_capability_for_work`, which policyengine-uk 2.129.0 removed, get a deprecation warning pointing to `uc_limited_capability_for_work` instead of a failed calculation.


## [5.5.2] - 2026-10-16

### Changed

- Update the PolicyEngine bundle to 6.5.0.


## [5.5.1] - 2026-10-15

### Fixed

- The live staging test lists a browser's saved policies within the Public API's page limit, so the staging deploy's integration step can pass.


## [5.5.0] - 2026-10-15

### Added

- Annual economy responses relay the simulation entrypoint's optional stage fields (`stage`, `progress`, `progress_max`, timestamps and `segments`) while a run is computing.


## [5.4.0] - 2026-10-15

### Added

- Add Auth0 user login and signed-out saving for app v3: /v2/me (provisioning, profile, export, upgrade of a browser's unauthenticated user at sign-in, account deletion), standard and unauthenticated user types identified by a bearer token or the PolicyEngine-Unauthenticated-User header, owner-scoped v1-anchored user associations for policies, households, simulations, and reports, a credential-free read of a saved report by its ID (/v2/shared-reports) so report links can be shared, and the user_identities schema.

### Changed

- Update the PolicyEngine bundle to 6.4.1.


## [5.3.3] - 2026-10-15

### Changed

- Enabled ruff's typing-only import rules (TC) and moved annotation-only imports under TYPE_CHECKING, keeping runtime imports for Pydantic, SQLModel, SQLAlchemy and FastAPI; a new test fails if a model base is missing from ruff's runtime-evaluated list or any model's annotations don't resolve.


## [5.3.2] - 2026-10-14

### Changed

- Moved the multi-line steps in the deploy pipeline (push.yml) into tested scripts, so every workflow run: step is now a single line.
- Ran ruff check in CI with the first group of rule families (imports, pyupgrade and other safe auto-fixes) and fixed every finding.


## [5.3.1] - 2026-10-14

### Changed

- Turned the remaining multi-line steps outside the deploy pipeline into single-line steps or a tested script, added tests for the Cloud Run image cleanup script, and fixed a shellcheck finding in the observability collector deploy script.


## [5.3.0] - 2026-10-14

### Added

- Made CLAUDE.md and the Copilot instructions thin pointers to AGENTS.md, required workflow logic longer than one line to live in tested and shellchecked scripts, and registered the tracking-issue rule.


## [5.2.1] - 2026-10-14

### Changed

- Update the PolicyEngine bundle to 6.3.4.

### Fixed

- Store list-valued UK region filters, such as England's nine English regions, as a JSON array in the catalog's existing filter text, so catalog extraction no longer fails on PolicyEngine 6.3.4.


## [5.2.0] - 2026-10-14

### Added

- Added a rules registry (rules/registry.toml) with a standard-library tool that validates it, checks every rule is enforced where it claims, and renders docs/generated/rules.md and the Rules block in AGENTS.md.


## [5.1.4] - 2026-10-13

### Changed

- Added CODEOWNERS for the rule machinery, pinned CI's ruff to the version in uv.lock with an explicit rule selection, made the v2 CRUD boundary tests discover modules so households and user_households are checked, and documented the tracking-issue, Fixes line and no-bypass PR rules. In a stack of pull requests, only the lowest unmerged one now runs the full PR workflow, behind a new "CI complete" gate job that fails on the others.


## [5.1.3] - 2026-10-09

### Changed

- Temporarily remove the Scotland population live test while the upstream country filter is fixed and released; retain Scotland household coverage and restore population coverage with the corrected package.


## [5.1.2] - 2026-10-08

### Fixed

- Fix the live staging macro tests to use supported query parameters and the California household credit assertion to match the pinned model. Add local regression coverage and include HTTP response details in polling failures.


## [5.1.1] - 2026-10-08

### Fixed

- Run staging candidate deployment and integration tests on the same GitHub runner, and wait for candidate readiness again before live simulation tests run on a separate runner.


## [5.1.0] - 2026-10-07

### Added

- Add parallel live staging coverage for US federal and California tax credits and UK Universal Credit calculations.


## [5.0.1] - 2026-10-06

### Fixed

- Give every API process a unique metric resource identity and add repeatable deployment of the central OpenTelemetry Collector with a valid Google Monitoring location.


## [5.0.0] - 2026-10-05

### Breaking changes

- Replace large SPM diagnostic provenance payloads and duplicate completed-result SPM configuration with strict compact v2 receipts for household, society-wide, report, and Stage 12 artifact results. Older cached or stored SPM output is recalculated instead of translated, and runtime version values are required.

### Changed

- Update the API to PolicyEngine.py 6.2.1, including PolicyEngine Core 3.32.10, PolicyEngine US 2.2.1, PolicyEngine UK 2.102.3, and spm-calculator 1.0.0. Validate that simulation workers report the same bundle and SPM measurement settings before submitting US economy calculations.

### Fixed

- Use a dedicated read-only Hugging Face credential for private UK runtime data, synchronize GitHub-owned runtime secrets before Cloud Run deployment, and verify their values and access bindings.


## [4.2.5] - 2026-09-30

### Fixed

- Install the Cloud Run API environment from the checked-in uv lock so image rebuilds retain the reviewed dependency versions.


## [4.2.4] - 2026-09-29

### Fixed

- Keep observability middleware tests independent of simulation entrypoint configuration.


## [4.2.3] - 2026-09-29

### Changed

- Route API v1 structured logs, traces, and metrics through the explicit
  policyengine-observability 3.x runtime and propagate request context to
  the simulation entry service.


## [4.2.2] - 2026-09-24

### Changed

- Pull request validation now cancels runs for superseded commits.


## [4.2.1] - 2026-09-24

### Changed

- Added a nullable Stage 12 observability identifier column before the simulation observability rollout.


## [4.2.0] - 2026-09-22

### Removed

- Remove the deprecated `include_district_breakdowns` economy query parameter.


## [4.1.0] - 2026-09-21

### Added

- Add temporary Stage 12 comparison status and private artifact metadata so automatic society-wide comparison runs can record exact aggregate differences without changing user-visible results.


## [4.0.1] - 2026-09-18

### Fixed

- Align deployed economy integration tests with the default-only dataset request contract.


## [4.0.0] - 2026-09-18

### Breaking changes

- Economy endpoints now reject the `dataset` query parameter and use the default dataset from the deployed PolicyEngine bundle.


## [3.57.0] - 2026-09-17

### Added

- Add the temporary Stage 12 execution schema and canonical worker contracts for parallel v2 calculation validation without changing production API results.


## [3.56.3] - 2026-09-16

### Fixed

- Cloud Run candidate deployments now preserve existing public-invoker access instead of requesting an IAM policy update on every deployment.


## [3.56.2] - 2026-09-14

### Fixed

- Restore strict validation of undeclared economy query parameters and give each live calculation test a unique policy identity so it cannot reuse a result from an earlier deployment.


## [3.56.1] - 2026-09-11

### Fixed

- Ignore undeclared query parameters on the legacy economy routes instead of returning HTTP 400; declared parameters and the SPM selection object stay strictly validated. The release gate's live suite appends a staging_probe parameter that the typed parser had started rejecting.


## [3.56.0] - 2026-09-11

### Added

- Add certified canonical SPM settings, structured household input errors, stored selection replay, and cached calculation provenance. Expose metadata capability for an explicit app geography choice and reject unsupported canonical worker execution until its coordinated release is certified. Preserve the currently pinned legacy model without promoting dependency versions.

### Fixed

- Decide whether a bundle predates the canonical SPM contract from the installed country model's capability rather than an allowlist of bundle version strings, so an automated bundle bump no longer rejects every US request, and report an uncertified canonical bundle through the readiness probe instead of only on each request.
- Report every SPM failure with the offending field and reason rather than validator internals, whichever of a request, a bundle manifest, a worker capability or a country receipt failed; answer a country package installed without its Simulation with a typed configuration failure instead of an internal error, so the readiness probe reports not-ready rather than raising; reject an spm key on a country that has no SPM settings as unsupported rather than as a correctable null; resolve the capability probe's package by the repository's own country-package map and read any failure to load that package as a model without the canonical constructor rather than an internal error; and bring the served specification and the canonical SPM contract document back in line with what an omitted selection now does.
- Treat an omitted SPM selection as an inherited default rather than a chosen measurement, so a certified bundle no longer rejects a calculation or a stored household replay that never asked for one: its SPM-dependent variables come back null while the rest of the calculation succeeds, a household saved without a selection stores none and keeps its hash, and an explicit null selection is rejected instead of quietly inheriting the defaults.
- Match a canonical SPM receipt against a resolved selection by its settings rather than its exact JSON, so stored household replay hits the computed-household cache when the country omits null values, and report an unreadable country receipt as a typed configuration failure instead of an internal error.
- Parse explicit SPM selections on economy HTTP requests, report unsupported measurement
  years only when SPM executes, replay failed jobs and historical padded simulation IDs,
  validate cached household and worker receipts, and document economy/metadata SPM contracts.
- Persist typed canonical SPM worker failures for annual and budget-window requests,
  including invalid segmented results, so later polls replay the same code and
  message after API service recreation without contacting a vanished job. Preserve
  canonical cache identity and existing cache lifetime and runtime refresh rules.
  Preserve Stage 11 immutability for all stored households, including historical
  households without saved SPM settings; changed inputs, labels or settings require
  a new replacement household. Use a public worker PR documentation link.
- Record a terminal SPM failure when a stored economy result cannot be certified, so polling reaches an end instead of re-deriving the same rejection from the same payload, report a household's saved artifact hash that this deployment lacks as a configuration failure rather than a caller error, and keep validator internals out of SPM error messages.
- Use strict US numeric household identity consistently for simulation replay,
  and comparison report snapshots, preserving historical
  saved spellings. Document simulation persistence requests and responses in the
  served OpenAPI specification.
- Qualify mirrored policy identity against real MySQL JSON storage and PostgreSQL retries, retaining distinct native numeric inputs and rejecting conflicting historical mappings without rewriting them.
- Stop taking a locking read on the linked household row when creating a simulation: households are immutable, so the lock serialized against a mutation path that does not exist while a locking read of an absent numeric id took an InnoDB gap lock that briefly blocked unrelated household inserts.


## [3.55.0] - 2026-09-11

### Fixed

- Return HTTP 502 with the stored simulation error when an economy calculation fails.
- Return consistently sized, type-preserving arrays for household calculations that use axes.

### Removed

- Stop generating and caching unused household calculation traces.


## [3.54.4] - 2026-09-11

### Changed

- Declare command-only Make targets as phony so matching filesystem entries cannot cause Make to skip their recipes.


## [3.54.3] - 2026-09-11

### Fixed

- Pin the SPM calculator and generic image's certified model bundle to preserve the current threshold method and prevent dependency backtracking.


## [3.54.2] - 2026-09-10

### Fixed

- Allow production Cloud Run smoke tests to load shared integration fixtures without installing database dependencies.


## [3.54.1] - 2026-09-10

### Changed

- Test v1-to-v2 policy and household copying against disposable MySQL and PostgreSQL instead of repeatedly changing staging Cloud Run revisions.


## [3.54.0] - 2026-09-09

### Added

- Add API v2 immutable households and user-household associations with immediate API v1 household copying.


## [3.53.1] - 2026-09-04

### Changed

- Remove unnecessary Redis startup from legacy route tests so they run without a local Redis service.


## [3.53.0] - 2026-09-04

### Added

- Add US and UK API v2 policies and user-policy associations with immediate API v1 mutation mirroring while other v1-supported countries remain Cloud SQL-only.


## [3.52.0] - 2026-08-31

### Removed

- Removed the App Engine deployment path and its migration-only backend response
  header after completing the Cloud Run cutover.


## [3.51.0] - 2026-08-31

### Added

- Add the versioned API v2 metadata catalog and Cloud Run preview endpoints.


## [3.50.2] - 2026-08-30

### Changed

- Enforce the Cloud Armor metadata rate-limit rule; keep the calculate rule in preview.


## [3.50.1] - 2026-08-30

### Changed

- Update the PolicyEngine bundle to 5.2.0.


## [3.50.0] - 2026-08-23

### Removed

- Removed the AI analysis feature (simulation-analysis, tracer-analysis and ai-prompts endpoints, the Anthropic client and its deployment secrets); nothing live called it and it will be rebuilt during the Axiom migration.


## [3.49.3] - 2026-08-23

### Fixed

- Metadata endpoint streams responses above 20 MiB so uncompressed US metadata no longer exceeds Cloud Run's 32 MiB non-streamed response cap (fixes the /us/metadata 500 for clients that do not negotiate gzip).


## [3.49.2] - 2026-08-22

### Fixed

- Pin the anthropic SDK below 1.0: anthropic 1.0 (released 2026-08-20) removed HUMAN_PROMPT and the temperature keyword the AI analysis services pass to messages.stream(), and both the PR Test job and the Cloud Run image install with unpinned pip, so fresh builds would have failed at import (tests) or on AI-analysis cache misses (production). A contract test now checks the installed SDK's real stream() signature.


## [3.49.1] - 2026-08-19

### Fixed

- Fix the post-merge staging workflow so its predeployment test suite uses the local Redis service instead of inheriting managed-cache secret references.


## [3.49.0] - 2026-08-19

### Added

- Add the dormant API v2 Supabase and SQLModel foundation, and replace writable
  runtime SQLite and embedded production Redis with managed shared caching while
  preserving existing API behavior.


## [3.48.2] - 2026-08-12

### Fixed

- Remove a brittle architecture test that depended on a Towncrier fragment remaining after release.


## [3.48.1] - 2026-08-12

### Changed

- Migrate API v1 persistence to service-owned SQLAlchemy 2 sessions, direct mapped models, and a dedicated Cloud SQL/MySQL Alembic chain while preserving public API contracts. Add conditional pull-request migration qualification, mandatory release qualification, backup-before-DDL, and a fail-closed pre-deployment migration gate. Generated migrations remove the orphaned `question` prototype table, keep tracer storage local-only, require reform-impact execution IDs, and require callers to provide the reform-impact dataset explicitly.


## [3.48.0] - 2026-08-05

### Added

- Add selectable native FastAPI health, specification, and country metadata routes with Flask fallback and deployed parity gates.


## [3.47.3] - 2026-07-31

### Changed

- Route API v1 simulation requests through the qualified Cloud Run Simulation Entrypoint while retaining direct Modal routing as the deployment rollback path.


## [3.47.2] - 2026-07-30

### Fixed

- Propagate `X-PolicyEngine-Request-Id` from API requests to every synchronous
  simulation gateway request for end-to-end log correlation.


## [3.47.1] - 2026-07-30

### Fixed

- Require only the simulation upstream URL selected by each deployment environment, without relying on the inaccessible legacy `SIMULATION_API_URL` secret.


## [3.47.0] - 2026-07-29

### Added

- Add a Git-selected Cloud Run Simulation Entrypoint for API v1 calls while retaining direct Modal routing, with exact-revision deployment promotion and automatic immediate rollback.


## [3.46.4] - 2026-07-23

### Fixed

- Run a warmup calculate per country at Cloud Run startup and gate /readiness-check on it, so the endpoint reports ready only once the simulation machinery is compiled and the first real request is fast (previously the first calculate on a fresh worker took ~2 minutes, which readiness did not reflect). The startup-probe window is widened to the 480s platform maximum to cover the added warmup time.


## [3.46.3] - 2026-07-23

### Changed

- Raise the production Cloud Run service to max-instances 8 and apply the service-level warm floor (`--min`) from the deploy config so it is asserted on every deploy instead of only as live service state.


## [3.46.2] - 2026-07-22

### Changed

- Raise Cloud Run service-level warm capacity to 2 instances and correct the runbook flag.

### Fixed

- Gate Cloud Run traffic on an HTTP readiness startup probe so instances that are still importing no longer receive requests.


## [3.46.1] - 2026-07-21

### Changed

- Raise Cloud Run per-instance request concurrency from 4 to 6 to reduce bot-burst scale-out churn.


## [3.46.0] - 2026-07-21

### Added

- Add Cloud Armor rate-limiting runbook and policy snapshots for the public API load balancer.

### Fixed

- Return 400 instead of 500 when a calculate payload fails situation parsing.


## [3.45.1] - 2026-07-10

### Changed

- Update the PolicyEngine bundle to 4.20.3.


## [3.45.0] - 2026-07-09

### Added

- Add the ramp and rollback runbooks for the Cloud Run host cutover (logs-first gate checklist, three rollback classes) and scripts/compare_migration_baseline.py, which gates a candidate baseline against a reference baseline per probe (error rate ≤ +0.1pp, p95 ≤ ×1.20) for objective ramp decisions.
- Add the Stage 5 validation runbook for the Cloud Run host cutover: full-path checks via the api-lb hostname, the long-request proof, and the 50/50 weighted-routing test. Documentation only.


## [3.44.1] - 2026-07-08

### Fixed

- Serialize local sqlite initialization under a file lock so concurrent gunicorn worker boots cannot race the seed inserts or observe a partially initialized database.


## [3.44.0] - 2026-07-08

### Added

- Add the Stage 4 load-balancer provisioning runbook and the URL-map weight-change procedure for the Cloud Run host cutover. Documentation only; no infrastructure is created by this change.


## [3.43.17] - 2026-07-07

### Changed

- Prune Artifact Registry images automatically so the image repos stop growing without bound. After each deploy the pipeline keeps the 15 most recent Cloud Run images and deletes each removed App Engine version's Flex (`gae-flexible`) image. This bounds the ongoing growth of Artifact Registry storage (the repos had reached ~628 GiB / ~$45/mo).


## [3.43.16] - 2026-07-07

### Changed

- Configure both Cloud Run services' runtime from the Stage 2 capacity qualification — two gunicorn workers and request concurrency 4 on staging and production alike — plus production max-instances 4 and explicit staging scale-to-zero pins.


## [3.43.15] - 2026-07-07

### Changed

- Deploys now stop idle App Engine versions automatically. The staging version is stopped after its integration tests pass, and after a production promote only the two newest production versions stay warm while every other superseded version is stopped. Stopped versions are then pruned to the newest 10 production and newest 3 staging (older prod, older staging, and legacy timestamp-named versions are deleted). This removes always-on Flexible-environment VM cost from versions that serve no traffic, while keeping recent production versions available for rollback via `gcloud app versions start`.


## [3.43.14] - 2026-07-07

### Changed

- Deprecated the `national-with-breakdowns`, `national-with-breakdowns-test`, and
  `national-with-datasets` economy dataset aliases. API v1 now treats these as
  the default certified dataset and ignores the old district-breakdown query flag,
  so congressional district output can pass through from the sim API.


## [3.43.13] - 2026-07-07

### Fixed

- Lower the ASGI gzip compression level from 9 to 4 so large responses like /us/metadata spend seconds less CPU compressing on Cloud Run, restoring warm-latency parity with App Engine.


## [3.43.12] - 2026-07-06

### Fixed

- Wait for the production Cloud Run candidate to pass its readiness check before running smoke tests, matching the staging job, so tests no longer race the app import that now happens after the port binds.


## [3.43.11] - 2026-07-06

### Fixed

- Shorten the staging Cloud Run revision tag to fit Cloud Run's 46-character combined tag + service name limit, and fail fast in deploy validation when the limit is exceeded.


## [3.43.10] - 2026-07-06

### Changed

- Isolated staging Cloud Run deploys onto a dedicated policyengine-api-staging service and tagged every API response with an X-PolicyEngine-Backend header.


## [3.43.9] - 2026-07-03

### Changed

- Trigger PolicyEngine bundle update PRs from a `policyengine-release` repository dispatch sent by policyengine.py's release pipeline instead of polling PyPI every 30 minutes.


## [3.43.8] - 2026-07-03

### Changed

- Update policyengine to 4.18.9, which fixes a dataset-corruption bug: constructing a region-scoped dataset copy no longer auto-saves over the shared source dataset file it was filtered from.


## [3.43.7] - 2026-07-02

### Changed

- Update the PolicyEngine bundle to 4.18.8.


## [3.43.6] - 2026-07-01

### Changed

- Update the PolicyEngine bundle to 4.18.7 and use the certified bundle dataset defaults.


## [3.43.5] - 2026-07-01

### Changed

- Default US economy metadata to the certified Populace dataset while keeping CPS and enhanced CPS as explicit non-default legacy options.


## [3.43.4] - 2026-06-30

### Changed

- Update the PolicyEngine bundle to 4.18.5.


## [3.43.3] - 2026-06-29

### Fixed

- Restored gzip compression for Cloud Run metadata responses.


## [3.43.2] - 2026-06-29

### Changed

- Route economy simulations through the installed PolicyEngine .py bundle and derive bundled US/UK package versions from it.


## [3.43.1] - 2026-06-05

### Fixed

- Removed one-time Cloud Run API enablement and Artifact Registry repository creation from the deploy image build script.


## [3.43.0] - 2026-06-04

### Added

- Added a no-traffic Cloud Run candidate deployment path for the FastAPI shell.


## [3.42.0] - 2026-06-01

### Added

- Added a FastAPI ASGI compatibility shell that can serve the existing Flask API through WSGI fallback.


## [3.41.0] - 2026-06-01

### Added

- Added migration contract tests, typed migration registries, no-op source flags, migration-context logging, baseline capture tooling, and model-agnostic AI harness docs for the API v2 migration.


## [3.40.18] - 2026-05-29

### Changed

- Update PolicyEngine US to 1.715.2.


## [3.40.17] - 2026-05-21

### Changed

- Update PolicyEngine UK to 2.88.20.
- Update PolicyEngine US to 1.702.0.


## [3.40.16] - 2026-05-14

### Fixed

- Strip deprecated `medical_out_of_pocket_expenses` inputs from calculate requests before simulation and return a warning, and return structured `400` errors for unrecognized calculate inputs instead of surfacing engine errors.


## [3.40.15] - 2026-05-13

### Changed

- Update PolicyEngine US to 1.691.3.


## [3.40.14] - 2026-05-12

### Fixed

- Serialize date values in country metadata responses.


## [3.40.13] - 2026-05-12

### Changed

- Update PolicyEngine US to 1.690.7.


## [3.40.12] - 2026-05-05

### Fixed

- Expose report output run timestamps for report responses.


## [3.40.11] - 2026-05-05

### Fixed

- Stabilized deployed integration tests for slow simulation polling and staging cache reuse.


## [3.40.10] - 2026-05-05

### Fixed

- Raised the live integration HTTP timeout so staging `/us/calculate` smoke tests can complete during slower responses.


## [3.40.9] - 2026-05-05

### Fixed

- Added a budget-window economy endpoint that batches yearly impact calculations with bounded server-side concurrency and returns aggregated progress plus totals.


## [3.40.8] - 2026-04-29

### Changed

- Update PolicyEngine US and UK package pins and remove the PolicyEngine Core upper bound.


## [3.40.7] - 2026-04-28

### Fixed

- Cast time_period to string before posting to the simulation gateway. The gateway's request schema (policyengine-api-v2 PR #458) requires Optional[str], but the local policyengine package's SimulationOptions.TimePeriodType is int and model_dump re-emits int, which the gateway 422s.


## [3.40.6] - 2026-04-28

### Changed

- Move push-time API tests out of the App Engine Docker build and run them in sequence within the staging deploy workflow before the actual deploy.


## [3.40.5] - 2026-04-27

### Fixed

- Stop baking Google application credentials into the App Engine runtime image so Secret Manager access uses the attached runtime service account.


## [3.40.4] - 2026-04-27

### Fixed

- Fixed staging integration test collection by importing `redis` lazily inside the `rest_client` fixture instead of at `tests/conftest.py` module import time.


## [3.40.3] - 2026-04-27

### Fixed

- Fixed staged App Engine deploy automation to use `gcloud app deploy --quiet` instead of piping `yes`, preventing false CI failures after successful deployments. Also removed stale runtime, test-fixture, and README references to a nonexistent `policyengine_api/worker.py` process.


## [3.40.2] - 2026-04-25

### Fixed

- Fixed the staging App Engine deploy build by isolating gateway-auth unit tests from deploy-time auth environment variables.


## [3.40.1] - 2026-04-24

### Changed

- Require pull request CI to enforce a real changelog fragment so it matches the push-time versioning workflow.


## [3.40.0] - 2026-04-24

### Added

- Add Auth0 client-credentials bearer auth for outbound simulation-gateway calls in API v1, including `GATEWAY_AUTH_REQUIRED`, startup validation for partial auth configuration, Google Secret Manager support for the gateway client secret via `GATEWAY_AUTH_CLIENT_SECRET_RESOURCE`, and staged App Engine version deployments with a staging smoke test before production promotion.


## [3.39.2] - 2026-04-22

### Changed

- Temporarily pin `policyengine_core` below 3.24.0 to restore API v1 deployability while the simulation API auth rollout is completed and production has not yet picked up a fixed `policyengine_us` release.


## [3.39.1] - 2026-04-18

### Changed

- No functional change. Adds a changelog fragment so towncrier can build after the #3471 revert, which removed the only pending fragment and left the versioning job failing with "No changelog fragments found".


## [3.39.0] - 2026-04-18

### Added

- Outbound auth to the simulation API gateway. `SimulationAPIModal` now attaches an Auth0 `client_credentials` bearer token to every request to the Modal simulation gateway, via a new `GatewayAuthTokenProvider` that caches and refreshes tokens in-process. Configured by four env vars: `GATEWAY_AUTH_ISSUER`, `GATEWAY_AUTH_AUDIENCE`, `GATEWAY_AUTH_CLIENT_ID`, `GATEWAY_AUTH_CLIENT_SECRET`. If any are unset, no auth is attached (preserves local/dev behavior).


## [3.38.16] - 2026-04-17

### Fixed

- Reject unknown columns in `PUT /<country_id>/user-policy` with HTTP 400 and restrict writable fields to a whitelist, closing a SQL injection path where JSON keys were interpolated into the UPDATE statement.
- Move `@validate_country` below `@bp.route` in economy and AI-prompt routes so unknown country IDs are rejected with HTTP 400 instead of reaching the view function.
- Scope `update_household` by `country_id` so an update for one country cannot overwrite a household that shares the same numeric id under another country. Missing rows now raise `LookupError` instead of silently succeeding.
- Narrow the exception handlers in `simulation_routes` and `report_output_routes` so only `ValueError`, `pydantic.ValidationError`, and `jsonschema.ValidationError` are mapped to HTTP 400. Unexpected exceptions now propagate as 500 with a logged traceback instead of being silently relabelled as bad requests.
- `SimulationService.update_simulation` no longer rewrites `api_version` when the PATCH payload contains no user-supplied fields. The "no fields to update" guard now fires correctly so an empty PATCH returns 400 instead of silently bumping `api_version`.
- Use `hashlib.sha256` for API cache keys instead of Python's builtin `hash()`. `hash()` is salted per process (PYTHONHASHSEED), so workers could produce different keys for identical inputs and miss the cache.
- `get_simulations` now always applies a LIMIT, clamps `max_results` to `[1, 1000]`, and binds it as a parameter, eliminating the f-string SQL fragment and the unbounded-scan risk.
- Replace the bare `except:` around wealth-decile impact computation in `endpoints/economy/compare.py` with `except Exception:` plus `logger.exception(...)` so SystemExit/KeyboardInterrupt can still propagate and failures are visible in logs.
- Constituency-level country filters in `uk_constituency_breakdown` now use `code.startswith("E"/"S"/"W"/"N")` instead of `"E"/"S"/"W"/"N" not in code`, matching the local-authority pattern already used elsewhere in the file and preventing a constituency's country letter from leaking into other buckets.


## [3.38.15] - 2026-04-17

### Changed

- Dual-write live simulation and report create/update traffic into the new run tables, keep parent run pointers in sync, and harden report mutations to remain country-scoped and transactionally consistent.


## [3.38.14] - 2026-04-15

### Changed

- Add internal report and simulation spec, alias, and run services for the report-output run migration.


## [3.38.13] - 2026-04-14

### Changed

- Add additive report and simulation run schema scaffolding for the report-output run migration.


## [3.38.12] - 2026-04-13

### Changed

- Update PolicyEngine US to 1.634.9.


## [3.38.11] - 2026-04-13

### Fixed

- Attach PolicyEngine bundle metadata to economy results.


## [3.38.10] - 2026-04-09

### Changed

- Update PolicyEngine US to 1.633.2.


## [3.38.9] - 2026-04-09

### Fixed

- Version economy caches and report output reuse against the full runtime, and strip stale congressional district payloads from legacy US reports so clients refresh district outcomes from live state summaries.


## [3.38.8] - 2026-04-08

### Changed

- Update PolicyEngine US to 1.633.1.


## [3.38.7] - 2026-04-07

### Changed

- Update PolicyEngine US to 1.632.5.


## [3.38.6] - 2026-03-23

### Changed

- Update PolicyEngine US to 1.606.1.


## [3.38.5] - 2026-03-20

### Changed

- Country package update workflow now creates separate, version-specific PRs for each package instead of bundling updates into a single force-pushed branch.


## [3.38.4] - 2026-03-20

### Changed

- Replace push-based country package bump with cron-based workflow that polls PyPI every 30 minutes. Fix Docker login to use GITHUB_TOKEN instead of expired PAT.

### Fixed

- Fix versioning job authentication by replacing expired PAT with GitHub App token.


## [3.38.3] - 2026-03-11

### Fixed

- Update bump_country_package.py for pyproject.toml migration.


## [3.38.2] - 2026-03-10

### Changed

- Migrated from changelog_entry.yaml to towncrier fragments to eliminate merge conflicts.


# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), 
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.38.1] - 2026-03-06 17:10:50

### Changed

- Update PolicyEngine US to 1.592.4

## [3.38.0] - 2026-03-06 14:02:26

### Changed

- Migrated from setup.py to pyproject.toml with hatchling build backend

## [3.37.0] - 2026-03-06 13:31:16

### Changed

- Switched code formatter from Black to Ruff.

## [3.36.0] - 2026-03-04 20:05:30

### Changed

- Upgraded SQLAlchemy from v1 (>=1.4,<2) to v2 (>=2,<3) for Python 3.14 compatibility. Replaced removed engine.execute() with connection-based execution, updated LegacyRow to Row, and added _ResultProxy wrapper for eager result fetching.

## [3.35.4] - 2026-03-03 22:00:30

### Changed

- Update PolicyEngine US to 1.590.2

## [3.35.3] - 2026-03-03 02:36:04

### Changed

- Update PolicyEngine US to 1.590.0

## [3.35.2] - 2026-02-26 15:44:39

### Changed

- Update PolicyEngine US to 1.587.1

## [3.35.1] - 2026-02-26 01:16:43

### Fixed

- Fixed deploy Dockerfile by replacing stale base Docker image (Python 3.10) with python:3.11 directly.

## [3.35.0] - 2026-02-24 17:31:20

### Added

- Added Python 3.14 support and dropped Python 3.10.

## [3.34.3] - 2026-02-24 15:24:21

### Fixed

- Fix intra-decile income change formula that doubled all percentage changes.

## [3.34.2] - 2026-02-16 16:12:14

### Changed

- Update PolicyEngine US to 1.562.3

## [3.34.1] - 2026-02-04 21:15:46

### Changed

- Update PolicyEngine US to 1.550.1

## [3.34.0] - 2026-02-04 00:34:28

### Added

- Add place-level region support for US Census places with format place/{STATE_ABBREV}-{PLACE_FIPS}

## [3.33.6] - 2026-02-03 15:31:31

### Changed

- Update PolicyEngine US to 1.550.0

## [3.33.5] - 2026-01-23 22:30:43

### Changed

- Update PolicyEngine US to 1.514.0

## [3.33.4] - 2026-01-23 19:02:50

### Added

- Ingredient metadata (policy IDs, process ID) to simulation API calls for improved Logfire tracing

## [3.33.3] - 2026-01-20 19:57:25

### Changed

- Updated model version alignment check to use Modal gateway instead of GCP and only verify US versions.

## [3.33.2] - 2026-01-20 19:27:06

## [3.33.1] - 2026-01-20 16:34:03

### Changed

- Update PolicyEngine US to 1.508.0

## [3.33.0] - 2026-01-15 06:55:58

### Changed

- Society-wide reports for the US nationwide now call district breakdown-enabled simulation API

## [3.32.0] - 2026-01-14 22:02:55

### Changed

- Enable Modal simulation API by default instead of GCP Workflows

## [3.31.1] - 2026-01-14 21:25:34

### Fixed

- Updated tests to expect Enhanced CPS dataset by default

## [3.31.0] - 2026-01-14 20:30:23

### Added

- Modal simulation API support alongside GCP Workflows for economy calculations
- SimulationAPIModal class for HTTP-based job submission and polling
- Factory function to select between GCP and Modal backends via USE_MODAL_SIMULATION_API env var
- Status constants for both GCP and Modal execution states
- Unit tests for Modal client, factory, and status handling

### Changed

- EconomyService now handles both GCP and Modal execution status values

## [3.30.4] - 2026-01-13 13:30:17

### Changed

- Update PolicyEngine US to 1.499.0

## [3.30.3] - 2026-01-06 17:11:08

### Changed

- Increase RAM back to 24 GB (matches deployment settings pre-Nov. 2025)

## [3.30.2] - 2025-12-23 20:08:56

### Changed

- Increased CPU and RAM to prevent frequent crashing.

## [3.30.1] - 2025-12-19 12:14:41

### Fixed

- Reduced memory to 8gb

## [3.30.0] - 2025-12-16 10:27:20

### Added

- Metadata for UK local authorities
- Calculation of UK local authority-level outputs

## [3.29.3] - 2025-12-11 11:59:27

### Added

- US congressional district metadata

### Changed

- US simulations use default datasets from .py
- Upgraded .py version to 0.7.0

## [3.29.2] - 2025-12-11 11:17:26

### Changed

- Update PolicyEngine US to 1.457.0

## [3.29.1] - 2025-12-11 10:42:05

## [3.29.0] - 2025-12-09 16:28:44

### Changed

- Set dataset to None for US state-level simulations in economy service

## [3.28.22] - 2025-12-08 11:26:45

### Changed

- Downgraded push action Python versions to 3.11 to fix faiss-cpu install error.
- Ensured deploy occurs after checking that API can run with updated model version.

## [3.28.21] - 2025-12-01 18:12:09

### Changed

- Update PolicyEngine US to 1.444.1

## [3.28.20] - 2025-11-25 20:03:04

### Changed

- Update PolicyEngine US to 1.441.0

## [3.28.19] - 2025-11-20 14:32:26

## [3.28.18] - 2025-11-20 14:01:58

### Changed

- Revert Python version to 3.11 in GitHub Actions workflow

## [3.28.17] - 2025-11-18 15:57:43

### Changed

- Update PolicyEngine US to 1.435.0

## [3.28.16] - 2025-11-14 21:43:16

### Added

- Handling for year values in report_output records

## [3.28.15] - 2025-11-12 00:20:18

### Changed

- Update PolicyEngine US to 1.432.8

## [3.28.14] - 2025-10-23 15:57:11

### Changed

- Update PolicyEngine US to 1.425.4

## [3.28.13] - 2025-10-20 14:24:28

### Changed

- Updated simulation table and PATCH endpoint to contain output structures present in report_outputs.

## [3.28.12] - 2025-10-19 22:42:32

### Changed

- Update PolicyEngine US to 1.423.0

## [3.28.11] - 2025-10-17 23:49:56

### Added

- Output storage for household simulation calculations in simulations table

## [3.28.10] - 2025-10-08 05:35:21

### Changed

- Make error_message optional within report service

## [3.28.9] - 2025-10-04 16:29:29

### Changed

- Update PolicyEngine US to 1.408.1

## [3.28.8] - 2025-10-03 01:58:54

### Changed

- Update PolicyEngine US to 1.407.4

## [3.28.7] - 2025-10-03 00:00:00

### Changed

- Use latest data version for UK automatically.

## [3.28.6] - 2025-10-01 21:42:27

### Changed

- Update PolicyEngine US to 1.407.3

## [3.28.5] - 2025-09-30 15:41:52

### Changed

- Fixed app.yaml timeout key

## [3.28.4] - 2025-09-30 15:00:06

### Changed

- Attempted to fix deployments using gunicorn preload option and modified readiness check timeouts

## [3.28.3] - 2025-09-29 15:14:52

### Changed

- Update PolicyEngine US to 1.407.0

## [3.28.2] - 2025-09-25 21:19:43

### Fixed

- Removed HF API calls.

## [3.28.1] - 2025-09-19 12:56:22

## [3.28.0] - 2025-09-13 19:43:47

### Added

- Simulation endpoints for creating and retrieving simulation metadata
- Report output endpoints for managing report data
- SimulationService and ReportOutputService classes
- {'Database schema': 'simulation table for policy + geography metadata'}
- {'Database schema': 'report_outputs table for storing report data'}

## [3.27.14] - 2025-09-11 15:06:14

### Added

- API setup Logging

### Changed

- Reverted app.yaml settings to previous values

## [3.27.13] - 2025-09-10 19:00:29

### Changed

- Increased check_interval_sec to be greater than timeout_sec in app.yaml

## [3.27.12] - 2025-09-10 12:27:27

### Changed

- Increase timeouts for each GCP readiness check and for all checks collectively.

## [3.27.11] - 2025-09-09 21:27:12

### Changed

- Update PolicyEngine US to 1.395.1

## [3.27.10] - 2025-09-09 13:42:03

### Changed

- Formatted tracer analysis service file to fix linting issue in main

## [3.27.9] - 2025-08-18 21:25:42

### Fixed

- UK economic impacts by setting version to latest.

## [3.27.8] - 2025-08-12 15:59:24

### Changed

- Update PolicyEngine US to 1.369.0

## [3.27.7] - 2025-08-07 16:18:14

### Changed

- Update PolicyEngine US to 1.366.2

## [3.27.6] - 2025-08-05 18:30:31

### Changed

- Bump policyengine-us to 1.360.0

## [3.27.5] - 2025-08-04 23:24:33

### Changed

- Refactored test_varying_your_earnings to better serve testing needs

## [3.27.4] - 2025-08-01 20:24:35

## [3.27.3] - 2025-07-26 02:50:40

### Changed

- Upgraded FRS to 2023-24 version

## [3.27.2] - 2025-07-24 13:55:59

### Changed

- Update PolicyEngine CANADA to 0.96.3

## [3.27.1] - 2025-07-24 00:59:55

### Added

- Added a version check for `policyengine_us` in `push.yml` to wait for the version to appear on PyPI before proceeding with the installation.

## [3.27.0] - 2025-07-23 19:24:16

### Fixed

- UK dataset updated.

## [3.26.5] - 2025-07-16 11:54:01

### Fixed

- UK package updated.

## [3.26.4] - 2025-07-10 04:19:05

### Changed

- Update PolicyEngine US to 1.337.0

## [3.26.3] - 2025-07-09 19:35:29

### Changed

- Update PolicyEngine US to 1.338.0

## [3.26.2] - 2025-07-03 04:01:12

### Changed

- Update PolicyEngine US to 1.334.0

## [3.26.1] - 2025-07-02 16:54:02

### Changed

- Update PolicyEngine US to 1.331.0

## [3.26.0] - 2025-07-01 18:50:15

### Changed

- Refactored get_economic_impacts function to improve modularity and maintainability
- Passed include_cliffs value to simulation API to enable cliff impacts

## [3.25.17] - 2025-06-30 16:43:08

### Changed

- Update PolicyEngine US to 1.327.2

## [3.25.16] - 2025-06-28 19:00:58

### Changed

- Increase API memory from 16GB to 24GB

## [3.25.15] - 2025-06-27 21:05:11

### Changed

- Increased GCP time to readiness threshold from 400 to 600 seconds.

## [3.25.14] - 2025-06-26 19:55:58

### Changed

- Update PolicyEngine US to 1.327.0

## [3.25.13] - 2025-06-25 15:29:48

### Changed

- Update PolicyEngine US to 1.323.0

## [3.25.12] - 2025-06-24 16:46:08

### Changed

- Passed include_cliffs value to simulation API to enable cliff impacts

## [3.25.11] - 2025-06-23 21:07:35

### Changed

- Update PolicyEngine US to 1.321.0

## [3.25.10] - 2025-06-23 18:58:27

### Changed

- Improved user profile test to pass unused user ID; in future, this test should be fully refactored.

## [3.25.9] - 2025-06-23 15:50:20

### Changed

- Modified simulation analysis InboundParameters schema to properly capture API output changes.
- Updated tests to reflect new schema.

## [3.25.8] - 2025-06-20 18:37:35

### Changed

- Update PolicyEngine US to 1.320.0

## [3.25.7] - 2025-06-19 20:52:10

### Changed

- Reupgraded to Claude-4 and instructed the AI only to explain policies without commentary or quotes.

## [3.25.6] - 2025-06-19 19:27:26

### Added

- test automatic git tag publish

## [3.25.5] - 2025-06-19 18:45:32

### Fixed

- Added functions and tests to handle invalid or incorrect input parameters.

## [3.25.4] - 2025-06-19 02:05:34

### Added

- Added `.env.example` file with all relevant environment variables and example values for local setup.
- Modified Makefile `install` target to auto-copy `.env.example` to `.env` if `.env` does not exist.

## [3.25.3] - 2025-06-12 16:32:30

### Fixed

- Incorrect variable usage in the UK package.

## [3.25.2] - 2025-06-12 12:17:52

### Fixed

- GCP specs made sensible.

## [3.25.1] - 2025-06-11 09:28:54

### Changed

- Update PolicyEngine UK to 2.32.0

## [3.25.0] - 2025-06-10 21:40:43

## [3.24.1] - 2025-06-10 17:34:58

### Changed

- Properly pass args to API v1 run method

## [3.24.0] - 2025-06-10 09:44:12

### Changed

- Simulations run off APIv2.

## [3.23.4] - 2025-06-09 23:13:23

### Added

- GitHub Actions workflow to prevent deployment if simulation API does not possess model version defined in full API

## [3.23.3] - 2025-06-09 11:47:54

### Changed

- Update PolicyEngine US to 1.309.0

## [3.23.2] - 2025-06-06 22:01:31

### Changed

- Update PolicyEngine US to 1.307.0

## [3.23.1] - 2025-06-06 15:47:51

### Fixed

- Reverted a previous PR.

## [3.23.0] - 2025-06-06 14:39:05

### Added

- GitHub Actions checks that full API and simulation API model versions are in sync

## [3.22.17] - 2025-06-05 21:59:22

### Fixed

- Bug with the 2023 CPS.

## [3.22.16] - 2025-06-04 20:50:25

### Changed

- Improved logging within API

## [3.22.15] - 2025-06-04 11:53:20

### Fixed

- Pass country and data versions to APIv2.

## [3.22.14] - 2025-06-03 23:18:58

### Fixed

- V2 comparisons.

## [3.22.13] - 2025-06-03 21:22:08

### Changed

- Update PolicyEngine US to 1.302.0

## [3.22.12] - 2025-06-03 11:25:31

### Added

- Bash script to check for model versions within simulation API; not yet integrated into GitHub Actions.

## [3.22.11] - 2025-05-30 22:26:39

### Changed

- Update PolicyEngine US to 1.300.0

## [3.22.10] - 2025-05-30 18:59:49

### Changed

- Update PolicyEngine US to 1.299.1

## [3.22.9] - 2025-05-30 13:23:29

### Changed

- Update PolicyEngine US to 1.298.0

## [3.22.8] - 2025-05-28 22:05:53

### Changed

- Temporarily downgraded Claude to 3.5 Sonnet.

## [3.22.7] - 2025-05-28 11:04:12

### Changed

- Update PolicyEngine UK to 2.28.2

## [3.22.6] - 2025-05-27 17:45:02

### Changed

- Update the claude version

## [3.22.5] - 2025-05-27 13:54:11

### Changed

- Update PolicyEngine UK to 2.28.1

## [3.22.4] - 2025-05-27 07:09:00

### Changed

- Created test_create_profile.py to test the create_profile function.

## [3.22.3] - 2025-05-22 21:13:24

### Changed

- Update PolicyEngine US to 1.289.1

## [3.22.2] - 2025-05-22 17:52:59

### Changed

- Update PolicyEngine US to 1.289.0

## [3.22.1] - 2025-05-22 13:10:29

### Changed

- Update PolicyEngine US to 1.288.0

## [3.22.0] - 2025-05-20 21:23:24

## [3.21.1] - 2025-05-20 16:17:08

### Changed

- Update PolicyEngine US to 1.287.0

## [3.21.0] - 2025-05-17 21:06:43

### Added

- test_update_profile.py to test for update_profile method under user_service.py

## [3.20.8] - 2025-05-15 00:51:20

### Fixed

- Logging uses GCP client.

## [3.20.7] - 2025-05-14 16:21:06

### Added

- Semi-structured logging for API v1 failures

### Changed

- Updated .py version

## [3.20.6] - 2025-05-14 13:43:57

### Changed

- Update PolicyEngine US to 1.282.1

## [3.20.5] - 2025-05-13 22:05:50

### Added

- API v1 and v2 country package version data to GCP logging

## [3.20.4] - 2025-05-13 21:27:23

### Changed

- Update PolicyEngine US to 1.281.0

## [3.20.3] - 2025-05-13 18:38:59

### Changed

- Update PolicyEngine US to 1.280.1

## [3.20.2] - 2025-05-13 11:31:09

### Changed

- Update PolicyEngine US to 1.276.0

## [3.20.1] - 2025-05-12 21:16:29

### Changed

- Update PolicyEngine US to 1.272.0

## [3.20.0] - 2025-05-12 07:52:21

### Added

- New logging structure
- New logging outputs for simulation API v1 and v2 runs

### Changed

- Rolled back to simulation API v1

## [3.19.5] - 2025-05-11 20:36:16

### Changed

- Update PolicyEngine US to 1.270.0

## [3.19.4] - 2025-05-09 10:45:43

### Added

- Added setup method for simulation API config dict
- Added methods to convert API v1 to simulation API config items

## [3.19.3] - 2025-05-08 19:59:28

### Changed

- Update PolicyEngine US to 1.269.0

## [3.19.2] - 2025-05-08 14:17:36

### Changed

- Update PolicyEngine UK to 2.24.2

## [3.19.1] - 2025-05-07 14:44:52

### Changed

- Update PolicyEngine US to 1.265.3

## [3.19.0] - 2025-05-06 23:37:50

### Added

- Refactored tests for set_policy_service

## [3.18.4] - 2025-05-05 15:50:32

### Fixed

- github deploy actions can no longer run concurrently.

## [3.18.3] - 2025-05-01 20:51:56

### Changed

- Update PolicyEngine US to 1.265.0

## [3.18.2] - 2025-05-01 14:14:52

### Added

- Utah state tax reform test.

## [3.18.1] - 2025-04-29 14:04:30

## [3.18.0] - 2025-04-25 14:34:39

### Changed

- Economic impacts from APIv1 to APIv2

## [3.17.6] - 2025-04-25 11:21:26

### Changed

- Update PolicyEngine UK to 2.24.0

## [3.17.5] - 2025-04-22 21:04:05

### Added

- Created .coveragerc file created to exclude test files from the coverage report

## [3.17.4] - 2025-04-22 14:46:15

### Changed

- Update PolicyEngine US to 1.254.0

## [3.17.3] - 2025-04-19 00:54:32

### Changed

- File formating and related import tags

## [3.17.2] - 2025-04-17 18:46:34

### Changed

- Re-pinned policyengine-core version to 3.16.6

## [3.17.1] - 2025-04-16 18:49:28

### Changed

- Fixed tracer parsing function. It was not properly handling variables whose names are substrings of other variables.

## [3.17.0] - 2025-04-16 18:29:11

### Added

- Tests for execute_analysis function

## [3.16.6] - 2025-04-16 12:35:21

### Added

- Ability to return APIv2 results.

## [3.16.5] - 2025-04-14 20:46:17

### Changed

- Extended Google Cloud build timeout to 40 minutes

## [3.16.4] - 2025-04-14 08:57:48

### Changed

- Update PolicyEngine US to 1.250.0

## [3.16.3] - 2025-04-11 14:27:31

### Fixed

- Comparison to APIv2 correctly compares 0s.

## [3.16.2] - 2025-04-09 10:57:06

### Fixed

- Allowed for None/{} comparisons (v1/v2).

## [3.16.1] - 2025-04-08 08:13:39

### Changed

- Update PolicyEngine US to 1.247.0

## [3.16.0] - 2025-04-08 08:08:47

### Changed

- Handle economy simulations in the Simulation API.

## [3.15.7] - 2025-04-06 16:12:40

### Changed

- Update PolicyEngine US to 1.245.0

## [3.15.6] - 2025-04-03 17:25:33

### Changed

- Update PolicyEngine US to 1.240.5

## [3.15.5] - 2025-04-03 13:02:55

### Changed

- Update PolicyEngine UK to 2.22.8

## [3.15.4] - 2025-04-02 22:48:13

### Changed

- Corrected readiness check path in app.yaml
- Lowered readiness check timeout threshold

## [3.15.3] - 2025-04-02 16:20:27

### Changed

- Deployment readiness check timeout to 1000s.

## [3.15.2] - 2025-04-02 08:24:52

### Changed

- Update PolicyEngine US to 1.240.1

## [3.15.1] - 2025-04-01 22:52:34

### Changed

- Extended the readiness check value in GCP

## [3.15.0] - 2025-04-01 16:06:09

### Changed

- US and UK year impacts extended by 1.

## [3.14.8] - 2025-03-27 01:52:01

### Added

- Created test cases for get_profile() in user_service.py

## [3.14.7] - 2025-03-27 01:47:18

### Changed

- Fixed bug in parse_tracer_output method that incorrectly returned empty tracer due to bad regex matching
- Updated the test fixtures to align with production tracer structure
- Modified the test module for parse_tracer_output target method

## [3.14.6] - 2025-03-26 18:11:12

### Changed

- Update PolicyEngine UK to 2.22.6

## [3.14.5] - 2025-03-26 15:05:55

### Changed

- Update PolicyEngine UK to 2.22.5

## [3.14.4] - 2025-03-26 14:54:48

### Changed

- Update PolicyEngine US to 1.230.0

## [3.14.3] - 2025-03-26 10:11:36

### Changed

- Update PolicyEngine UK to 2.22.4

## [3.14.2] - 2025-03-24 14:33:27

### Changed

- Update PolicyEngine US to 1.226.0

## [3.14.1] - 2025-03-24 08:21:01

### Changed

- Update PolicyEngine UK to 2.22.2

## [3.14.0] - 2025-03-21 06:46:14

### Added

- new test module for tracer_analysis_service.parse_tracer_output funtion
- fixture file for testing module

### Changed

- tracer_analysis_service.parse_tracer_output to perform input validation
- tracer_analysis_service.parse_tracer_output to fix suffixed-variable false-positive issue

## [3.13.4] - 2025-03-21 06:37:42

### Fixed

- fixed the issue in test_metadata_service

## [3.13.3] - 2025-03-21 06:34:34

### Changed

- TestGetTracer updated the file name and resolved issues
- tracer_fixture_service added new file structure for fitures

## [3.13.2] - 2025-03-19 21:12:15

### Changed

- Update PolicyEngine UK to 2.22.1

## [3.13.1] - 2025-03-17 10:50:56

### Changed

- Update PolicyEngine US to 1.214.0

## [3.13.0] - 2025-03-15 00:31:52

### Added

- Refactored test for get policy service
- Refactored tests for get get_policy_json

## [3.12.12] - 2025-03-14 01:07:33

### Changed

- Update PolicyEngine US to 1.213.1

## [3.12.11] - 2025-03-11 13:49:35

### Changed

- Update PolicyEngine US to 1.209.1

## [3.12.10] - 2025-03-10 12:55:10

### Changed

- Update PolicyEngine US to 1.208.0

## [3.12.9] - 2025-03-05 15:56:31

### Changed

- Update PolicyEngine US to 1.207.0

## [3.12.8] - 2025-03-04 20:47:07

### Added

- Error handling for Claude streaming error messages

### Changed

- Modified how Claude streaming messages are handled

## [3.12.7] - 2025-03-04 07:00:56

### Changed

- Update PolicyEngine US to 1.205.0

## [3.12.6] - 2025-03-03 12:31:18

### Changed

- Update PolicyEngine UK to 2.22.0

## [3.12.5] - 2025-03-01 15:43:36

### Changed

- Update PolicyEngine US to 1.204.0

## [3.12.4] - 2025-02-28 20:59:57

### Changed

- Altered UK constituency data addresses to use new public Hugging Face model

## [3.12.3] - 2025-02-28 15:58:06

### Changed

- Update PolicyEngine UK to 2.20.0

## [3.12.2] - 2025-02-28 14:31:14

### Changed

- Update PolicyEngine US to 1.203.1

## [3.12.1] - 2025-02-28 01:35:52

## [3.12.0] - 2025-02-28 00:53:50

### Added

- Created tests to confirm that expiring environment variables are still valid

## [3.11.11] - 2025-02-25 21:08:59

### Fixed

- Allowed for None values in UK constituency impact outputs

## [3.11.10] - 2025-02-25 16:34:23

### Changed

- Update PolicyEngine UK to 2.19.3

## [3.11.9] - 2025-02-25 15:02:53

### Changed

- PolicyEngine UK updated to 2.19.2.

## [3.11.8] - 2025-02-25 13:53:21

### Added

- Unit tests for UK country filter functionality with constituencies

### Fixed

- Bug causing UK country filters to fail with constituency outputs

## [3.11.7] - 2025-02-24 23:54:23

### Changed

- Update PolicyEngine US to 1.202.2

## [3.11.6] - 2025-02-24 18:12:13

### Fixed

- Bug causing some scale parameters to not change.

## [3.11.5] - 2025-02-24 17:41:51

### Fixed

- Bug causing UK country filters to fail.

## [3.11.4] - 2025-02-24 15:28:19

### Changed

- Update PolicyEngine UK to 2.19.1

## [3.11.3] - 2025-02-24 15:07:16

### Changed

- Update PolicyEngine US to 1.202.1

## [3.11.2] - 2025-02-24 11:42:02

### Fixed

- Constituency data returns in dictionary form, not `BaseModel`.

## [3.11.1] - 2025-02-22 07:47:21

### Changed

- Update PolicyEngine US to 1.202.0

## [3.11.0] - 2025-02-21 19:09:17

### Added

- UK parliamentary constituency outputs.

## [3.10.6] - 2025-02-21 17:41:01

### Changed

- Monkeypatched local_database
- Refactored fixtures folder to make clearer which are valid and which need refactoring

## [3.10.5] - 2025-02-20 16:27:59

### Changed

- Update PolicyEngine US to 1.201.0

## [3.10.4] - 2025-02-20 13:52:58

### Changed

- Update PolicyEngine US to 1.200.1

## [3.10.3] - 2025-02-20 11:43:20

### Changed

- Update PolicyEngine US to 1.200.0

## [3.10.2] - 2025-02-18 02:14:08

### Changed

- Update PolicyEngine US to 1.197.0

## [3.10.1] - 2025-02-14 21:29:29

### Changed

- Update PolicyEngine US to 1.196.1

## [3.10.0] - 2025-02-14 00:49:17

### Added

- AI prompt template file for society-wide simulation analyses

### Changed

- AIAnalysisService to return JSON instead of streaming outputs when analysis already exists inside db
- SimulationAnalysisService and TracerAnalysisService to injest these changes

## [3.9.9] - 2025-02-13 01:32:46

### Changed

- Update PolicyEngine US to 1.195.0

## [3.9.8] - 2025-02-13 00:33:29

### Changed

- Temporarily patched errors in state-level ECPS decile data

## [3.9.7] - 2025-02-11 00:48:37

### Changed

- checkout action from v3 to v4 and setup-gcloud from v1 to v2

## [3.9.6] - 2025-02-06 21:26:46

### Changed

- Refactored test files
- Created example unit tests for household service

## [3.9.5] - 2025-02-05 13:57:53

### Changed

- Update PolicyEngine US to 1.187.2

## [3.9.4] - 2025-02-04 19:00:10

### Changed

- Update PolicyEngine US to 1.187.1

## [3.9.3] - 2025-02-04 18:04:16

### Added

- conftest.py configuration file for tests folder

## [3.9.2] - 2025-02-04 16:30:08

### Added

- added test coverage report generation

## [3.9.1] - 2025-02-03 22:36:12

### Changed

- Update PolicyEngine US to 1.187.0

## [3.9.0] - 2025-01-31 00:38:45

### Changed

- Refactored policy endpoints to use new API structure

## [3.8.6] - 2025-01-29 20:20:31

### Changed

- metadata_route to add status and message values to the response object

## [3.8.5] - 2025-01-29 16:27:23

### Changed

- Update PolicyEngine US to 1.183.1

## [3.8.4] - 2025-01-28 16:27:35

### Changed

- Update PolicyEngine US to 1.182.2

## [3.8.3] - 2025-01-27 13:56:08

### Changed

- Update PolicyEngine US to 1.182.0

## [3.8.2] - 2025-01-24 17:17:11

### Changed

- Update PolicyEngine US to 1.181.0

## [3.8.1] - 2025-01-22 10:58:53

### Changed

- Update PolicyEngine US to 1.180.1

## [3.8.0] - 2025-01-22 05:11:18

### Added

- Pointing the API directly to HuggingFace data downloads.

## [3.7.14] - 2025-01-22 04:35:25

### Changed

- Update PolicyEngine US to 1.180.0

## [3.7.13] - 2025-01-19 15:40:18

### Changed

- Update PolicyEngine US to 1.176.2

## [3.7.12] - 2025-01-17 19:26:30

### Changed

- Update PolicyEngine US to 1.176.1

## [3.7.11] - 2025-01-17 13:53:42

### Changed

- Described method to run worker in debug mode

## [3.7.10] - 2025-01-13 15:57:57

### Changed

- Update PolicyEngine US to 1.172.0

## [3.7.9] - 2025-01-08 02:04:21

### Changed

- Updated PolicyEngine US to 1.168.1.

## [3.7.8] - 2025-01-06 16:09:37

### Changed

- Update PolicyEngine US to 1.168.0

## [3.7.7] - 2025-01-04 00:04:43

## [3.7.6] - 2025-01-03 21:14:38

### Changed

- Update PolicyEngine US to 1.167.1

## [3.7.5] - 2025-01-03 16:14:56

### Changed

- updated the user_profile endpoints to use blueprints instead of endpoints.

### Fixed

- updated the user profile endpoint to resist injection attacks on update.

## [3.7.4] - 2024-12-28 03:54:13

### Changed

- Update PolicyEngine US to 1.167.0

## [3.7.3] - 2024-12-27 22:12:01

### Changed

- Update PolicyEngine US to 1.166.0

## [3.7.2] - 2024-12-24 21:57:10

### Changed

- Update PolicyEngine US to 1.164.0

## [3.7.1] - 2024-12-23 15:51:28

### Fixed

- Refactored metadata endpoint to remove improperly nested result JSON

## [3.7.0] - 2024-12-20 19:36:36

### Changed

- Refactored household endpoints to match new API structure

## [3.6.10] - 2024-12-18 02:59:52

### Changed

- Update PolicyEngine US to 1.162.0

## [3.6.9] - 2024-12-16 16:24:53

### Changed

- Update PolicyEngine US to 1.161.2

## [3.6.8] - 2024-12-14 00:02:24

### Changed

- Update PolicyEngine US to 1.161.1

## [3.6.7] - 2024-12-09 19:29:15

### Changed

- /<country_id>/metadata is now implemented via a blueprint/service instead of endpoint.

## [3.6.6] - 2024-12-05 17:15:35

### Changed

- Update PolicyEngine US to 1.160.0

## [3.6.5] - 2024-12-05 11:49:53

### Changed

- Update PolicyEngine UK to 2.17.0

## [3.6.4] - 2024-12-04 22:11:05

### Added

- Hugging Face connection token to CI/CD scripts and Docker image build script

## [3.6.3] - 2024-12-04 15:35:00

### Changed

- Update PolicyEngine CANADA to 0.96.2

## [3.6.2] - 2024-12-02 18:02:15

### Changed

- Update PolicyEngine US to 1.154.1

## [3.6.1] - 2024-11-29 09:19:35

### Changed

- Update PolicyEngine UK to 2.16.0

## [3.6.0] - 2024-11-27 20:25:17

### Added

- dataset descriptor to various endpoints and controllers enabling enhanced CPS runs for any specified region

## [3.5.1] - 2024-11-26 15:59:05

### Changed

- Update PolicyEngine US to 1.153.0

## [3.5.0] - 2024-11-25 21:55:51

### Added

- Testing for simulation payload validators

### Changed

- Refactored AI endpoints to match new routes/services/jobs architecture
- Disabled default buffering on App Engine deployments for AI endpoints
- Updated relevant tests

## [3.4.0] - 2024-11-25 10:39:19

### Fixed

- Bug causing UK impacts to crash.

## [3.3.3] - 2024-11-23 00:21:18

### Changed

- validate_country to decorator for validation on applicable functions

## [3.3.2] - 2024-11-21 13:05:23

## [3.3.1] - 2024-11-21 04:05:52

### Changed

- Update PolicyEngine US to 1.150.0

## [3.3.0] - 2024-11-19 23:12:23

### Changed

- Refactored country agnostic code to use American English, changed "labour" to "labor"

## [3.2.1] - 2024-11-19 13:24:01

### Changed

- Update PolicyEngine UK to 2.15.1

## [3.2.0] - 2024-11-19 10:06:07

### Changed

- Refactored routes to use Flask Blueprint
- Refactored economy-wide simulations to operate as distinct services
- Moved worker-driven code to jobs, which inherit from new BaseJob class

### Fixed

- Cliff impact calculations

## [3.1.2] - 2024-11-18 11:35:27

### Changed

- Update PolicyEngine US to 1.144.0

## [3.1.1] - 2024-11-11 00:46:00

### Changed

- Modified GCP shell script to drop Bash-specific for loop

## [3.1.0] - 2024-11-11 00:03:47

## [3.0.0] - 2024-11-08 23:46:57

### Changed

- Renamed endpoints containing underscores (user_policy, user_profile, liveness_check & readiness_check) to use hyphens; updated tests

## [2.3.4] - 2024-11-08 23:37:42

### Fixed

- removed redundant route declaration for GET /simulation.

## [2.3.3] - 2024-11-06 19:03:55

### Fixed

- Removed simulation chunking.

## [2.3.2] - 2024-11-05 14:49:05

### Changed

- Update PolicyEngine UK to 2.15.1

## [2.3.1] - 2024-11-05 13:14:41

### Fixed

- Use cloud database for policy.
- Error logs now show again.

## [2.3.0] - 2024-11-05 11:45:05

### Added

- Chunking and baseline/reform parallelisation.

## [2.2.25] - 2024-11-04 12:49:27

### Changed

- Update PolicyEngine US to 1.137.4

## [2.2.24] - 2024-11-01 22:30:37

### Changed

- Update PolicyEngine US to 1.137.3

## [2.2.23] - 2024-11-01 16:08:29

### Changed

- Update PolicyEngine US to 1.137.2

## [2.2.22] - 2024-10-30 17:42:00

### Changed

- Update PolicyEngine UK to 2.15.0

## [2.2.21] - 2024-10-30 15:12:57

### Changed

- Update PolicyEngine UK to 2.14.1

## [2.2.20] - 2024-10-30 14:26:09

### Changed

- Update PolicyEngine UK to 2.14.1

## [2.2.19] - 2024-10-30 10:21:34

### Changed

- Update PolicyEngine US to 1.136.2

## [2.2.18] - 2024-10-29 20:15:07

### Changed

- Update PolicyEngine US to 1.136.1

## [2.2.17] - 2024-10-29 19:34:26

### Changed

- Changed to use google-github-actions/auth instead of service_account_key

## [2.2.16] - 2024-10-29 14:11:39

### Changed

- Update PolicyEngine US to 1.136.0

## [2.2.15] - 2024-10-28 20:53:09

### Changed

- Re-enable Python 3.11

## [2.2.14] - 2024-10-28 17:15:17

### Changed

- Revert previous db change; don't use local db in production

## [2.2.13] - 2024-10-28 12:30:34

### Changed

- Update PolicyEngine UK to 2.14.0

## [2.2.12] - 2024-10-28 11:12:07

### Changed

- Update PolicyEngine UK to 2.13.2

## [2.2.11] - 2024-10-27 23:51:34

### Changed

- Upgraded to Python 3.11

## [2.2.10] - 2024-10-27 23:23:00

### Changed

- Update PolicyEngine US to 1.133.0

## [2.2.9] - 2024-10-24 14:17:22

### Changed

- Update PolicyEngine UK to 2.13.1

## [2.2.8] - 2024-10-24 11:15:09

### Changed

- Update PolicyEngine UK to 2.13.0

## [2.2.7] - 2024-10-24 09:13:10

### Changed

- Update PolicyEngine US to 1.132.0

## [2.2.6] - 2024-10-23 14:19:11

### Changed

- Update PolicyEngine UK to 2.12.0

## [2.2.5] - 2024-10-23 09:44:58

### Changed

- Update PolicyEngine UK to 2.11.0

## [2.2.4] - 2024-10-22 10:47:25

### Changed

- Update PolicyEngine UK to 2.10.0

## [2.2.3] - 2024-10-22 08:50:29

### Changed

- Update PolicyEngine UK to 2.9.0

## [2.2.2] - 2024-10-21 20:57:52

### Changed

- Update PolicyEngine US to 1.129.3

## [2.2.1] - 2024-10-21 12:55:19

### Changed

- Update PolicyEngine UK to 2.8.0

## [2.2.0] - 2024-10-21 11:00:46

### Changed

- PolicyEngine UK bumped to 2.7.0.
- Government revenue in the UK switch to include employer NI.

## [2.1.6] - 2024-10-19 19:47:44

### Changed

- Update PolicyEngine UK to 2.6.0

## [2.1.5] - 2024-10-17 22:19:45

### Changed

- Update PolicyEngine UK to 2.4.0

## [2.1.4] - 2024-10-17 16:01:24

### Changed

- Changed infinite value representation from ".inf" to "Infinity"

## [2.1.3] - 2024-10-17 10:27:41

### Changed

- Update PolicyEngine UK to 2.3.0

## [2.1.2] - 2024-10-16 13:24:12

### Changed

- Update PolicyEngine UK to 2.2.0

## [2.1.1] - 2024-10-15 20:03:02

### Changed

- Update PolicyEngine US to 1.127.0

## [2.1.0] - 2024-10-15 18:59:24

### Added

- added fix to return correct status codes for no policies found in get_policy_search endpoint

## [2.0.5] - 2024-10-15 12:57:00

### Changed

- Update PolicyEngine UK to 2.1.1

## [2.0.4] - 2024-10-14 20:59:49

### Changed

- Change wording for ELI5 prompt in microsimulation ai analysis

## [2.0.3] - 2024-10-14 19:47:55

### Changed

- Update PolicyEngine US to 1.117.0

## [2.0.2] - 2024-10-11 14:48:23

### Added

- Test to prevent errors when running multiple simulations with neutralized variables

## [2.0.1] - 2024-10-10 20:38:28

### Changed

- Explicitly use stream_with_context in execute_tracer_analysis

## [2.0.0] - 2024-10-09 19:44:08

### Added

- /tracer_analysis endpoint for household tracer outputs
- Database for simulation tracer outputs

### Changed

- /analysis endpoint renamed to /simulation_analysis endpoint
- Simulation runs now write tracer output to database
- Simulation analysis runs now return ReadableStreams
- Refactored Claude interaction code to be decoupled from endpoints

## [1.34.2] - 2024-10-09 15:29:57

### Changed

- Update PolicyEngine US to 1.115.0

## [1.34.1] - 2024-10-09 11:25:27

### Changed

- Update PolicyEngine US to 1.114.0

## [1.34.0] - 2024-10-07 22:02:30

## [1.33.3] - 2024-10-07 21:44:10

## [1.33.2] - 2024-10-07 14:44:40

### Changed

- Update PolicyEngine US to 1.110.0

## [1.33.1] - 2024-09-30 09:52:58

### Changed

- Update PolicyEngine US to 1.103.0

## [1.33.0] - 2024-09-26 14:37:28

## [1.32.0] - 2024-09-26 00:02:30

### Changed

- {'README.md': 'Updated instructions for branch creation'}

## [1.31.1] - 2024-09-25 18:11:37

### Changed

- Update PolicyEngine US to 1.93.0

## [1.31.0] - 2024-09-25 16:43:29

### Added

- Improvements to status reporting, with a new /simulations endpoint.

## [1.30.1] - 2024-09-24 20:28:50

### Added

- Tests based upon Oregon Rebate (Measure 118)

## [1.30.0] - 2024-09-24 09:28:47

### Added

- True subsetting for regional breakdowns.

## [1.29.1] - 2024-09-23 15:13:17

### Changed

- Update PolicyEngine US to 1.89.0

## [1.29.0] - 2024-09-20 22:22:39

### Added

- Added check for invalid country in get_analysis endpoint

## [1.28.6] - 2024-09-19 18:09:32

### Changed

- Update PolicyEngine US to 1.85.3

## [1.28.5] - 2024-09-18 19:59:30

### Changed

- Update PolicyEngine UK to 2.1.1

## [1.28.4] - 2024-09-18 18:48:27

### Changed

- Update PolicyEngine US to 1.81.0

## [1.28.3] - 2024-09-17 04:49:37

### Changed

- Update PolicyEngine US to 1.80.0

## [1.28.2] - 2024-09-14 20:28:44

### Changed

- Use the 2024 CPS in the compute_economy function.

## [1.28.1] - 2024-09-14 18:37:15

### Changed

- Update PolicyEngine US to 1.79.1

## [1.28.0] - 2024-09-05 18:33:24

### Changed

- {'README.md': 'Updated instructions for local testing and API configuration'}

## [1.27.15] - 2024-09-04 00:13:14

### Changed

- Update PolicyEngine US to 1.71.1
- Update PolicyEngine Canada to 0.96.1
- Update PolicyEngine UK to 1.7.3
- Remove explicit PolicyEngine Core dependency, since it is in country packages.

## [1.27.14] - 2024-09-01 18:31:57

### Changed

- Update PolicyEngine US to 1.68.0

## [1.27.13] - 2024-08-31 19:25:41

### Changed

- Update PolicyEngine US to 1.67.0

## [1.27.12] - 2024-08-31 17:17:01

### Changed

- Filter negative income deciles out of decile_impact and wealth_decile_impact prior to calculating

## [1.27.11] - 2024-08-27 00:28:45

### Changed

- Update PolicyEngine US to 1.63.0

## [1.27.10] - 2024-08-23 16:48:50

### Changed

- Update PolicyEngine US to 1.61.0

## [1.27.9] - 2024-08-22 20:58:54

### Changed

- Update PolicyEngine UK to 1.7.1

## [1.27.8] - 2024-08-21 15:34:17

### Changed

- Update PolicyEngine US to 1.57.1

## [1.27.7] - 2024-08-20 02:41:03

### Changed

- Update PolicyEngine US to 1.57.0

## [1.27.6] - 2024-08-19 19:01:34

### Changed

- Update PolicyEngine US to 1.56.1

## [1.27.5] - 2024-08-18 17:12:53

### Changed

- Update PolicyEngine US to 1.55.0

## [1.27.4] - 2024-08-17 23:06:11

### Changed

- Update PolicyEngine US to 1.54.3

## [1.27.3] - 2024-08-17 19:02:11

### Changed

- Update PolicyEngine US to 1.54.2

## [1.27.2] - 2024-08-17 17:11:21

### Changed

- Update PolicyEngine US to 1.54.1

## [1.27.1] - 2024-08-16 15:51:29

### Changed

- Update PolicyEngine US to 1.52.0

## [1.27.0] - 2024-08-16 13:08:46

### Added

- Expanded budgetary window to 10 years.

## [1.26.45] - 2024-08-16 12:01:13

### Changed

- Update PolicyEngine US to 1.51.1

## [1.26.44] - 2024-08-15 12:03:15

### Changed

- Update PolicyEngine UK to 1.7.0

## [1.26.43] - 2024-08-13 23:48:26

### Changed

- Increased max GCP instances to 2

## [1.26.42] - 2024-08-13 16:16:42

### Changed

- Update PolicyEngine US to 1.50.0

## [1.26.41] - 2024-08-12 16:47:46

### Changed

- Update PolicyEngine US to 1.47.0

## [1.26.40] - 2024-08-10 20:58:28

### Changed

- Update PolicyEngine US to 1.45.2

## [1.26.39] - 2024-08-10 11:47:40

### Changed

- Update PolicyEngine US to 1.45.1

## [1.26.38] - 2024-08-08 18:33:50

### Changed

- Update PolicyEngine US to 1.44.1

## [1.26.37] - 2024-08-06 17:47:19

### Changed

- Update PolicyEngine US to 1.42.1

## [1.26.36] - 2024-08-02 03:51:46

### Changed

- Update PolicyEngine US to 1.39.0

## [1.26.35] - 2024-08-01 20:18:44

### Fixed

- Updated README, fixed typo.

## [1.26.34] - 2024-08-01 15:54:44

### Changed

- Increased max_tokens in Claude AI summary to 1500

## [1.26.33] - 2024-08-01 14:12:25

### Changed

- Update PolicyEngine US to 1.37.0

## [1.26.32] - 2024-07-31 07:32:36

### Changed

- Update PolicyEngine US to 1.35.0

## [1.26.31] - 2024-07-30 20:43:17

### Changed

- Update PolicyEngine US to 1.34.7

## [1.26.30] - 2024-07-30 17:07:51

### Changed

- Update PolicyEngine US to 1.34.5

## [1.26.29] - 2024-07-30 13:26:31

### Changed

- Update PolicyEngine UK to 1.4.0

## [1.26.28] - 2024-07-30 12:58:41

### Changed

- Update PolicyEngine US to 1.34.4

## [1.26.27] - 2024-07-30 02:34:58

### Changed

- Update PolicyEngine US to 1.34.3

## [1.26.26] - 2024-07-29 21:30:42

### Changed

- Update PolicyEngine US to 1.34.2

## [1.26.25] - 2024-07-29 17:07:09

### Changed

- Update PolicyEngine UK to 1.3.0

## [1.26.24] - 2024-07-26 09:52:22

### Changed

- Update PolicyEngine UK to 1.1.0

## [1.26.23] - 2024-07-26 03:19:23

### Changed

- Update PolicyEngine US to 1.34.1

## [1.26.22] - 2024-07-25 13:24:02

### Changed

- Update PolicyEngine US to 1.33.1

## [1.26.21] - 2024-07-25 10:20:30

### Changed

- Update PolicyEngine US to 1.32.0

## [1.26.20] - 2024-07-24 20:41:05

### Changed

- Update PolicyEngine US to 1.31.2

## [1.26.19] - 2024-07-23 04:40:00

### Changed

- Update PolicyEngine US to 1.28.0

## [1.26.18] - 2024-07-21 16:36:36

### Changed

- Update PolicyEngine US to 1.25.2

## [1.26.17] - 2024-07-21 05:33:36

### Changed

- Update PolicyEngine US to 1.25.0

## [1.26.16] - 2024-07-19 09:59:40

### Changed

- Update PolicyEngine UK to 1.0.0

## [1.26.15] - 2024-07-17 19:29:50

### Changed

- Update PolicyEngine US to 1.22.0

## [1.26.14] - 2024-07-15 18:45:40

### Fixed

- Removed explicit filepath from GCP launch Dockerfile

## [1.26.13] - 2024-07-15 18:20:27

### Fixed

- Made repairs to GCP launch Dockerfile

## [1.26.12] - 2024-07-15 04:11:20

### Fixed

- Updated Dockerfile pull address

## [1.26.11] - 2024-07-14 22:40:34

### Changed

- Update PolicyEngine UK to 0.86.3

## [1.26.10] - 2024-07-14 22:32:42

### Changed

- Update PolicyEngine US to 1.21.0

## [1.26.9] - 2024-07-14 22:18:26

### Changed

- Return to using Python 3.10
- Use standard-build Python image for Docker container

## [1.26.8] - 2024-07-02 22:44:34

### Changed

- Update PolicyEngine US to 1.12.0

## [1.26.7] - 2024-07-02 15:50:34

### Changed

- Update PolicyEngine US to 1.8.0

## [1.26.6] - 2024-06-28 20:15:30

### Changed

- Update PolicyEngine UK to 0.85.0

## [1.26.5] - 2024-06-28 16:52:36

### Changed

- Update PolicyEngine UK to 0.84.0

## [1.26.4] - 2024-06-28 03:01:48

### Changed

- Temporarily downgraded to Python 3.9 pending Dockerfile changes

## [1.26.3] - 2024-06-28 01:02:50

### Changed

- Update PolicyEngine UK to 0.83.2

## [1.26.2] - 2024-06-26 00:15:58

### Changed

- Upgraded to Python 3.10

## [1.26.1] - 2024-06-25 03:00:34

### Changed

- Update PolicyEngine US to 0.796.0

## [1.26.0] - 2024-06-24 05:03:05

### Changed

- Updated to Claude 3.5 Sonnet.

## [1.25.7] - 2024-06-21 19:44:57

### Changed

- Update PolicyEngine US to 0.794.2

## [1.25.6] - 2024-06-20 02:27:42

### Changed

- Update PolicyEngine US to 0.792.0

## [1.25.5] - 2024-06-19 21:11:34

### Changed

- Update PolicyEngine US to 0.791.0

## [1.25.4] - 2024-06-19 21:09:22

### Added

- queue_position to response for active jobs

### Changed

- Display "Your position in the queue is 0" instead of "Your position in the queue is None" for active jobs

## [1.25.3] - 2024-06-12 15:43:55

### Changed

- Update PolicyEngine US to 0.788.0

## [1.25.2] - 2024-06-11 22:54:28

### Changed

- Update PolicyEngine US to 0.787.0

## [1.25.1] - 2024-06-11 12:31:12

### Changed

- Update PolicyEngine US to 0.785.2

## [1.25.0] - 2024-06-11 08:38:31

### Added

- 2028 and 2029 UK impacts.

## [1.24.9] - 2024-06-11 08:10:06

### Changed

- Update PolicyEngine UK to 0.82.0

## [1.24.8] - 2024-06-10 22:00:50

### Changed

- Update PolicyEngine US to 0.785.1

## [1.24.7] - 2024-06-10 17:29:17

### Changed

- Update PolicyEngine US to 0.785.0

## [1.24.6] - 2024-06-08 02:46:31

### Changed

- Update PolicyEngine US to 0.783.0

## [1.24.5] - 2024-06-07 15:11:17

### Changed

- Update PolicyEngine US to 0.780.2

## [1.24.4] - 2024-06-07 08:35:57

### Changed

- Update PolicyEngine UK to 0.80.0

## [1.24.3] - 2024-06-04 23:18:47

### Changed

- Update PolicyEngine US to 0.779.2

## [1.24.2] - 2024-05-30 21:20:01

### Added

- Calculation of overall relative LSR impacts

## [1.24.1] - 2024-05-30 16:24:46

### Changed

- Calculates relative LSR impacts using baseline earnings, not household market income

## [1.24.0] - 2024-05-29 09:54:55

### Fixed

- Added extra safety check on deciles.

## [1.23.5] - 2024-05-28 12:24:43

### Changed

- Update PolicyEngine UK to 0.79.0

## [1.23.4] - 2024-05-27 22:44:23

### Changed

- Update PolicyEngine UK to 0.78.0

## [1.23.3] - 2024-05-24 19:41:01

### Changed

- Update PolicyEngine US to 0.777.5

## [1.23.2] - 2024-05-24 13:12:54

### Changed

- Update PolicyEngine US to 0.777.3

## [1.23.1] - 2024-05-23 17:36:00

### Changed

- Update PolicyEngine UK to 0.77.0

## [1.23.0] - 2024-05-19 09:50:45

### Added

- Hours response handling.

## [1.22.2] - 2024-05-17 00:35:24

### Changed

- Update PolicyEngine US to 0.776.0

## [1.22.1] - 2024-05-13 16:23:44

### Changed

- Converted get_analysis SQL GET statement argument to tuple-type

## [1.22.0] - 2024-05-13 14:26:36

### Added

- Decile breakdowns for labor supply impacts.

## [1.21.0] - 2024-05-09 20:04:08

### Changed

- Replaced ChatGPT with Claude for analysis endpoint

## [1.20.8] - 2024-05-08 15:46:42

### Changed

- Update PolicyEngine US to 0.767.0

## [1.20.7] - 2024-05-08 13:22:46

### Added

- /.vscode to .gitignore

## [1.20.6] - 2024-05-08 06:38:32

### Changed

- Job timeouts to 20m.

## [1.20.5] - 2024-05-07 19:41:17

### Changed

- Update PolicyEngine US to 0.766.0

## [1.20.4] - 2024-05-07 09:28:03

### Fixed

- State taxes unfrozen in US sims.

## [1.20.3] - 2024-05-07 01:47:50

### Changed

- Update PolicyEngine US to 0.763.0

## [1.20.2] - 2024-05-06 20:20:20

### Changed

- Update PolicyEngine US to 0.761.0

## [1.20.1] - 2024-05-06 16:11:42

### Changed

- Update PolicyEngine US to 0.760.0

## [1.20.0] - 2024-05-02 12:12:36

### Added

- Revenue impacts of LSRs to outputs.

## [1.19.26] - 2024-05-01 17:08:44

### Changed

- Update PolicyEngine UK to 0.75.0

## [1.19.25] - 2024-04-30 19:43:56

### Changed

- Update PolicyEngine UK to 0.74.1

## [1.19.24] - 2024-04-29 20:00:20

### Changed

- Pinned policyengine-core to v. 2.19.0 or lower

## [1.19.23] - 2024-04-29 19:04:45

### Changed

- Update PolicyEngine US to 0.754.0

## [1.19.22] - 2024-04-29 14:01:56

### Changed

- Update PolicyEngine US to 0.753.0

## [1.19.21] - 2024-04-26 15:24:11

## [1.19.20] - 2024-04-26 15:23:39

### Changed

- get_user_policy controller now filters by country_id

## [1.19.19] - 2024-04-26 00:23:36

### Changed

- Update PolicyEngine US to 0.752.0

## [1.19.18] - 2024-04-24 18:12:35

### Changed

- Update PolicyEngine US to 0.750.3

## [1.19.17] - 2024-04-24 17:15:38

### Changed

- Altered how test_user_policy's test_nulls test removes test records

## [1.19.16] - 2024-04-24 12:06:42

### Changed

- Added script to convert user_policy SELECT statements with None values to SQL NULL values

## [1.19.15] - 2024-04-23 18:54:38

### Changed

- Update PolicyEngine US to 0.750.0

## [1.19.14] - 2024-04-23 03:04:12

### Changed

- Update PolicyEngine US to 0.748.0

## [1.19.13] - 2024-04-23 00:00:57

### Changed

- Update PolicyEngine CANADA to 0.95.0

## [1.19.12] - 2024-04-22 16:20:11

### Changed

- Fetch all user policies, not just those corresponding with current country

## [1.19.11] - 2024-04-22 16:17:17

### Changed

- set_user_policy now returns the data which has been entered, as well as the new policy's ID

## [1.19.10] - 2024-04-20 03:32:23

### Changed

- Update PolicyEngine US to 0.743.1

## [1.19.9] - 2024-04-19 08:56:58

### Changed

- Renamed user_policies table's "budgetary_cost" column to "budgetary_impact"

## [1.19.8] - 2024-04-18 10:37:44

### Changed

- user_profile POST requests now return complete user object, not just user_id
- Change timestamp values in user_policies and user_profiles databases to BIGINT types and update endpoints accordingly

## [1.19.7] - 2024-04-17 10:29:07

### Added

- Year, geography, budgetary_cost, updated_date, added_date, number_of_provisions, and api_version as rows in user_policy table
- PUT endpoint for handling updates to existing records
- user_profiles table that holds non-identifying user information
- POST endpoint to create records within user_profiles table
- GET endpoint for fetching records from user_profiles table
- PUT endpoint for updated user_profiles records

## [1.19.6] - 2024-04-16 13:43:56

### Changed

- Update PolicyEngine UK to 0.73.1

## [1.19.5] - 2024-04-16 00:55:51

### Changed

- Update PolicyEngine US to 0.739.0

## [1.19.4] - 2024-04-15 21:22:41

### Changed

- Update PolicyEngine US to 0.737.1

## [1.19.3] - 2024-04-15 16:12:17

### Added

- Function to ensure that only unique user policies are saved

## [1.19.2] - 2024-04-15 14:41:51

### Changed

- Update PolicyEngine US to 0.737.0

## [1.19.1] - 2024-04-13 14:52:31

### Changed

- Update PolicyEngine US to 0.733.1

## [1.19.0] - 2024-04-12 16:01:49

### Added

- user_policies database
- user_policy GET and POST routes

## [1.18.4] - 2024-04-11 12:50:10

### Changed

- Update PolicyEngine US to 0.728.0

## [1.18.3] - 2024-04-11 02:51:06

### Changed

- Update PolicyEngine US to 0.727.2

## [1.18.2] - 2024-04-09 21:00:48

## [1.18.1] - 2024-04-09 19:29:37

### Changed

- Update PolicyEngine US to 0.727.1

## [1.18.0] - 2024-04-04 14:05:05

### Fixed

- add units to parameters that were lacking units due to specification of units at a higher level (using rate_unit, for instance)

## [1.17.22] - 2024-03-27 20:14:54

### Changed

- Update PolicyEngine US to 0.717.0

## [1.17.21] - 2024-03-26 17:51:46

## [1.17.20] - 2024-03-26 14:42:08

### Changed

- Increased individual test timeout length to 350 seconds

## [1.17.19] - 2024-03-26 14:12:23

### Added

- Added flag to disable Pytest capturing temporarily

## [1.17.18] - 2024-03-25 18:41:40

### Changed

- Update PolicyEngine US to 0.715.0

## [1.17.17] - 2024-03-25 15:52:04

### Changed

- Update PolicyEngine US to 0.713.3

## [1.17.16] - 2024-03-22 19:15:53

### Changed

- Update PolicyEngine US to 0.713.1

## [1.17.15] - 2024-03-22 12:15:27

### Changed

- Update PolicyEngine US to 0.713.0

## [1.17.14] - 2024-03-22 02:30:54

### Changed

- Update PolicyEngine US to 0.712.0

## [1.17.13] - 2024-03-19 16:21:18

### Changed

- Update PolicyEngine US to 0.710.1

## [1.17.12] - 2024-03-19 00:07:32

### Added

- Various sections to README to more easily onboard contributors

## [1.17.11] - 2024-03-16 03:19:05

### Changed

- Update PolicyEngine US to 0.708.4

## [1.17.10] - 2024-03-15 21:44:35

### Changed

- Update PolicyEngine US to 0.708.3

## [1.17.9] - 2024-03-15 13:47:39

### Changed

- Update PolicyEngine US to 0.708.0

## [1.17.8] - 2024-03-15 12:21:53

### Changed

- Update PolicyEngine US to 0.707.0

## [1.17.7] - 2024-03-14 17:52:59

### Changed

- Update PolicyEngine US to 0.703.0

## [1.17.6] - 2024-03-14 13:39:08

### Changed

- Update PolicyEngine US to 0.700.0

## [1.17.5] - 2024-03-14 13:01:30

### Changed

- Update PolicyEngine US to 0.699.2

## [1.17.4] - 2024-03-13 20:47:11

### Changed

- Update PolicyEngine US to 0.699.0

## [1.17.3] - 2024-03-10 21:28:15

### Changed

- Update PolicyEngine US to 0.696.0

## [1.17.2] - 2024-03-06 23:36:26

### Changed

- Update PolicyEngine US to 0.691.1

## [1.17.1] - 2024-03-06 12:37:37

### Fixed

- Increased test timeout to 250s.

## [1.17.0] - 2024-03-06 11:47:00

### Changed

- UK and US versions updated.
- US enhanced CPS handling.

## [1.16.3] - 2024-03-05 17:41:42

### Changed

- Update PolicyEngine UK to 0.70.0

## [1.16.2] - 2024-03-04 22:34:57

### Changed

- Update PolicyEngine US to 0.688.2

## [1.16.1] - 2024-03-04 19:43:26

### Changed

- Update PolicyEngine UK to 0.69.1

## [1.16.0] - 2024-03-04 11:09:20

### Added

- Query param for policy search endpoint that returns only the first policy with a label-policy hash pair

## [1.15.42] - 2024-03-03 00:18:54

### Changed

- Update PolicyEngine US to 0.688.1

## [1.15.41] - 2024-02-28 11:04:13

### Changed

- Update PolicyEngine US to 0.684.0

## [1.15.40] - 2024-02-27 23:23:49

### Changed

- Update PolicyEngine US to 0.683.1

## [1.15.39] - 2024-02-26 21:18:51

### Changed

- Update PolicyEngine US to 0.682.0

## [1.15.38] - 2024-02-24 05:04:58

### Changed

- Update PolicyEngine US to 0.680.0

## [1.15.37] - 2024-02-24 00:21:41

### Changed

- Update PolicyEngine US to 0.679.1

## [1.15.36] - 2024-02-21 12:45:19

### Changed

- Update PolicyEngine US to 0.676.0

## [1.15.35] - 2024-02-21 03:07:57

### Changed

- Update PolicyEngine US to 0.675.0

## [1.15.34] - 2024-02-20 12:20:22

### Changed

- Update PolicyEngine UK to 0.69.0

## [1.15.33] - 2024-02-20 01:42:12

### Changed

- Update PolicyEngine US to 0.669.0

## [1.15.32] - 2024-02-18 18:37:01

### Changed

- Core unpinned, UK, US and Canada updated.

### Fixed

- Negative income deciles removed from outputs.

## [1.15.31] - 2024-02-14 17:40:21

### Changed

- Fixed the test_policy test

## [1.15.30] - 2024-02-14 13:20:25

### Changed

- Ensure that get_household_year doesn't break on empty age variable

## [1.15.29] - 2024-02-14 12:37:50

### Changed

- Altered set_policy controller behavior to prevent creation of multiple records when changing labels

## [1.15.28] - 2024-02-13 16:34:39

### Changed

- Update PolicyEngine US to 0.654.1

## [1.15.27] - 2024-02-08 21:49:02

### Changed

- Update PolicyEngine US to 0.648.3

## [1.15.26] - 2024-02-07 14:32:28

### Changed

- Update PolicyEngine US to 0.644.0

## [1.15.25] - 2024-02-01 21:36:49

### Changed

- Update PolicyEngine US to 0.637.4

## [1.15.24] - 2024-02-01 03:53:07

### Changed

- Update PolicyEngine US to 0.637.2

## [1.15.23] - 2024-01-29 18:31:47

### Changed

- Update PolicyEngine US to 0.635.0

## [1.15.22] - 2024-01-28 20:19:12

### Changed

- Update PolicyEngine UK to 0.65.0

## [1.15.21] - 2024-01-27 19:42:55

### Changed

- Updated code formatting for new black.
- Updated policyengine-us and policyengine-canada.

## [1.15.20] - 2024-01-25 20:33:11

### Changed

- Update PolicyEngine US to 0.632.0

## [1.15.19] - 2024-01-23 23:35:40

### Changed

- Altered deployment CPU number

## [1.15.18] - 2024-01-23 12:14:04

### Changed

- Update PolicyEngine US to 0.631.0

## [1.15.17] - 2024-01-22 16:52:12

### Changed

- Update PolicyEngine US to 0.629.2

## [1.15.16] - 2024-01-20 17:07:30

### Changed

- Update PolicyEngine US to 0.627.0

## [1.15.15] - 2024-01-17 18:13:03

### Added

- Enabled 2025 household calculations for US

## [1.15.14] - 2024-01-17 13:54:40

### Changed

- Update PolicyEngine US to 0.622.1

## [1.15.13] - 2024-01-16 22:11:34

### Changed

- Update PolicyEngine US to 0.621.0

## [1.15.12] - 2024-01-14 12:43:02

### Changed

- Update PolicyEngine US to 0.619.0

## [1.15.11] - 2024-01-12 13:37:44

### Changed

- Update PolicyEngine US to 0.617.0

## [1.15.10] - 2024-01-11 13:40:17

### Changed

- Update PolicyEngine US to 0.614.0

## [1.15.9] - 2024-01-10 16:13:06

### Changed

- Update PolicyEngine US to 0.610.1

## [1.15.8] - 2024-01-04 19:36:19

### Fixed

- Bug causing state tax revenues to be double counted.

## [1.15.7] - 2024-01-04 01:29:48

### Changed

- Update PolicyEngine US to 0.603.3

## [1.15.6] - 2024-01-03 18:00:44

### Changed

- Update PolicyEngine US to 0.603.0

## [1.15.5] - 2023-12-31 01:02:19

### Changed

- Removed hard-coded year from add_yearly_variables function

## [1.15.4] - 2023-12-30 10:27:22

### Added

- Automatic docker container builds on new versions.

## [1.15.3] - 2023-12-30 03:50:21

### Changed

- Update PolicyEngine US to 0.601.1

## [1.15.2] - 2023-12-29 01:12:14

### Changed

- Update PolicyEngine US to 0.600.1

## [1.15.1] - 2023-12-28 20:49:32

### Changed

- Update PolicyEngine US to 0.600.0

## [1.15.0] - 2023-12-28 13:37:15

### Added

- Labour supply response data to economic impacts.

## [1.14.28] - 2023-12-28 00:46:33

### Changed

- Update PolicyEngine US to 0.598.0

## [1.14.27] - 2023-12-27 13:04:21

### Fixed

- Budgetary impacts are now correct when market income changes.

## [1.14.26] - 2023-12-24 20:57:35

### Changed

- Update PolicyEngine US to 0.595.2

## [1.14.25] - 2023-12-22 16:55:56

### Changed

- Update PolicyEngine US to 0.595.0

## [1.14.24] - 2023-12-21 13:01:25

### Changed

- Update PolicyEngine US to 0.586.2

## [1.14.23] - 2023-12-20 20:29:00

### Fixed

- Pin core to address randomness issue.

## [1.14.22] - 2023-12-19 11:46:07

### Changed

- Update PolicyEngine US to 0.585.0

## [1.14.21] - 2023-12-18 04:24:45

### Changed

- Update PolicyEngine US to 0.584.1

## [1.14.20] - 2023-12-18 03:02:20

### Changed

- Upgrade all workflow actions.
- Upgrade to GPT-4 Turbo.
- Upgrade policyengine-core, policyengine-us, and policyengine-us.

## [1.14.19] - 2023-12-18 02:41:20

### Changed

- Update PolicyEngine US to 0.584.0

## [1.14.18] - 2023-12-16 16:16:01

### Changed

- Update PolicyEngine US to 0.583.0

## [1.14.17] - 2023-12-15 12:41:51

### Changed

- Update PolicyEngine US to 0.580.0

## [1.14.16] - 2023-12-14 12:19:34

### Changed

- Core bumped to 2.11.3

## [1.14.15] - 2023-12-11 12:30:18

### Changed

- Update PolicyEngine US to 0.571.2

## [1.14.14] - 2023-12-06 19:49:38

### Changed

- Update PolicyEngine US to 0.563.0

## [1.14.13] - 2023-12-06 18:17:04

### Changed

- Update PolicyEngine US to 0.561.1

## [1.14.12] - 2023-12-06 17:36:44

### Changed

- Update PolicyEngine US to 0.560.0

## [1.14.11] - 2023-12-05 17:00:43

### Changed

- Update PolicyEngine US to 0.558.1

## [1.14.10] - 2023-12-05 15:18:09

### Changed

- Update PolicyEngine US to 0.558.0

## [1.14.9] - 2023-12-05 14:01:49

### Changed

- Update PolicyEngine UK to 0.62.0

## [1.14.8] - 2023-11-28 19:12:43

### Changed

- Update PolicyEngine US to 0.541.1

## [1.14.7] - 2023-11-28 14:42:12

### Changed

- Bump -uk now that -us supports latest version of -core.

## [1.14.6] - 2023-11-28 12:13:02

### Changed

- Update PolicyEngine US to 0.540.0

## [1.14.5] - 2023-11-27 23:03:23

### Fixed

- Downgraded policyengine-core to fix US microsimulation bug.

## [1.14.4] - 2023-11-26 20:45:28

### Changed

- Update PolicyEngine UK to 0.61.3

## [1.14.3] - 2023-11-26 19:47:09

### Changed

- Update PolicyEngine US to 0.538.1

## [1.14.2] - 2023-11-23 19:13:40

### Changed

- Update PolicyEngine US to 0.538.0

## [1.14.1] - 2023-11-23 18:23:54

### Changed

- Update PolicyEngine UK to 0.61.1

## [1.14.0] - 2023-11-22 16:07:33

### Fixed

- Bumped Core to 2.11

## [1.13.4] - 2023-11-22 15:25:46

### Changed

- Update PolicyEngine UK to 0.60.0

## [1.13.3] - 2023-11-22 02:04:29

### Changed

- Update PolicyEngine US to 0.537.1

## [1.13.2] - 2023-11-20 23:48:29

### Changed

- Update PolicyEngine US to 0.536.1

## [1.13.1] - 2023-11-20 16:10:10

### Changed

- Update PolicyEngine US to 0.536.0

## [1.13.0] - 2023-11-20 12:06:42

### Changed

- Add option to specify full or only-selected-variables /calculate option.

## [1.12.27] - 2023-11-17 21:49:38

### Changed

- Update PolicyEngine US to 0.535.1

## [1.12.26] - 2023-11-17 20:10:03

### Changed

- Update PolicyEngine UK to 0.58.2

## [1.12.25] - 2023-11-15 21:10:30

### Changed

- Update PolicyEngine US to 0.534.0

## [1.12.24] - 2023-11-15 13:39:27

### Changed

- Update PolicyEngine US to 0.532.0

## [1.12.23] - 2023-11-13 21:44:42

### Changed

- Update PolicyEngine US to 0.529.0

## [1.12.22] - 2023-11-13 15:56:23

### Changed

- Update PolicyEngine US to 0.528.0

## [1.12.21] - 2023-11-12 22:38:45

### Changed

- Update PolicyEngine CANADA to 0.87.0

## [1.12.20] - 2023-11-12 01:38:56

### Changed

- Update PolicyEngine US to 0.527.0

## [1.12.19] - 2023-11-10 17:32:28

### Changed

- Update PolicyEngine US to 0.526.0

## [1.12.18] - 2023-11-09 02:55:05

### Changed

- Update PolicyEngine US to 0.523.1

## [1.12.17] - 2023-11-07 18:49:28

### Changed

- Update PolicyEngine US to 0.519.0

## [1.12.16] - 2023-11-06 16:00:32

### Changed

- Update PolicyEngine US to 0.518.5

## [1.12.15] - 2023-11-04 22:25:11

### Changed

- Update PolicyEngine US to 0.518.3

## [1.12.14] - 2023-11-04 05:26:48

### Changed

- Update PolicyEngine US to 0.518.1

## [1.12.13] - 2023-11-03 05:50:52

### Changed

- Update PolicyEngine US to 0.516.3

## [1.12.12] - 2023-11-02 22:29:45

### Changed

- Update PolicyEngine US to 0.516.2

## [1.12.11] - 2023-11-02 02:22:54

### Changed

- Update PolicyEngine US to 0.515.0

## [1.12.10] - 2023-11-01 19:25:39

### Changed

- Update PolicyEngine US to 0.514.2

## [1.12.9] - 2023-11-01 11:48:49

### Changed

- Update PolicyEngine US to 0.514.1

## [1.12.8] - 2023-11-01 02:50:00

### Changed

- Update PolicyEngine US to 0.514.0

## [1.12.7] - 2023-10-31 15:35:33

### Changed

- Repaired unit tests for calculate and household under policy endpoints

## [1.12.6] - 2023-10-30 12:53:16

### Changed

- Update PolicyEngine US to 0.513.0

## [1.12.5] - 2023-10-28 19:36:10

### Changed

- Update PolicyEngine US to 0.512.0

## [1.12.4] - 2023-10-28 17:07:54

### Changed

- Update PolicyEngine US to 0.511.0

## [1.12.3] - 2023-10-27 20:53:09

### Changed

- Update PolicyEngine UK to 0.58.1

## [1.12.2] - 2023-10-23 16:16:26

### Changed

- Update PolicyEngine US to 0.510.0

## [1.12.1] - 2023-10-22 22:12:09

### Changed

- Update PolicyEngine US to 0.509.0

## [1.12.0] - 2023-10-20 11:40:48

### Added

- Eternal and monthly variables to API-computed set.

## [1.11.36] - 2023-10-20 05:29:43

### Changed

- Update PolicyEngine US to 0.508.3

## [1.11.35] - 2023-10-19 22:45:37

### Changed

- Update PolicyEngine US to 0.508.2

## [1.11.34] - 2023-10-19 19:05:50

### Changed

- Update PolicyEngine US to 0.508.1

## [1.11.33] - 2023-10-18 00:13:55

### Changed

- Update PolicyEngine US to 0.506.1

## [1.11.32] - 2023-10-17 15:14:58

### Changed

- Update PolicyEngine UK to 0.57.0

## [1.11.31] - 2023-10-16 01:26:57

### Changed

- Update PolicyEngine US to 0.503.1

## [1.11.30] - 2023-10-14 14:36:44

### Changed

- Update PolicyEngine US to 0.502.1

## [1.11.29] - 2023-10-13 19:16:46

### Changed

- Update PolicyEngine US to 0.502.0

## [1.11.28] - 2023-10-12 23:29:10

### Changed

- Update PolicyEngine US to 0.501.1

## [1.11.27] - 2023-10-12 20:46:40

### Changed

- Update PolicyEngine US to 0.501.0

## [1.11.26] - 2023-10-12 20:01:13

### Changed

- Update PolicyEngine UK to 0.56.4

## [1.11.25] - 2023-10-11 01:35:56

### Changed

- Update PolicyEngine US to 0.499.0

## [1.11.24] - 2023-10-10 20:05:34

### Changed

- Update PolicyEngine US to 0.498.0

## [1.11.23] - 2023-10-09 21:55:20

### Changed

- Update PolicyEngine US to 0.497.2

## [1.11.22] - 2023-10-09 20:35:46

### Changed

- Update PolicyEngine UK to 0.56.3

## [1.11.21] - 2023-10-08 13:18:16

### Changed

- Update PolicyEngine CANADA to 0.86.2

## [1.11.20] - 2023-10-06 16:04:32

### Changed

- Update PolicyEngine CANADA to 0.86.1

## [1.11.19] - 2023-10-05 03:37:35

### Changed

- Update PolicyEngine CANADA to 0.86.0

## [1.11.18] - 2023-10-04 21:46:42

### Changed

- Update PolicyEngine US to 0.493.0

## [1.11.17] - 2023-10-04 13:24:04

### Changed

- Update PolicyEngine US to 0.492.0

## [1.11.16] - 2023-10-04 02:46:04

### Changed

- Update PolicyEngine US to 0.491.0

## [1.11.15] - 2023-10-03 04:45:13

### Changed

- Update PolicyEngine US to 0.488.1

## [1.11.14] - 2023-10-02 23:40:10

### Changed

- Update PolicyEngine US to 0.488.0

## [1.11.13] - 2023-10-02 16:29:39

### Changed

- Update PolicyEngine US to 0.487.0

## [1.11.12] - 2023-10-02 00:52:15

### Changed

- Update PolicyEngine US to 0.486.0

## [1.11.11] - 2023-09-29 22:48:00

### Changed

- Update PolicyEngine US to 0.485.0

## [1.11.10] - 2023-09-29 22:10:52

### Changed

- Update PolicyEngine US to 0.484.0

## [1.11.9] - 2023-09-29 21:50:36

### Changed

- Update PolicyEngine CANADA to 0.85.0

## [1.11.8] - 2023-09-29 17:42:08

### Changed

- Update PolicyEngine US to 0.483.0

## [1.11.7] - 2023-09-28 17:52:35

### Changed

- Update PolicyEngine US to 0.482.1

## [1.11.6] - 2023-09-27 18:46:35

### Changed

- Update PolicyEngine US to 0.481.0

## [1.11.5] - 2023-09-27 14:38:33

### Changed

- Add script to add default variables to household situation before enqueuing for calculation
- Add endpoint for updating existing households
- Add test US household that contains variables not present in the policyengine-us package
- Add various tests for new features

## [1.11.4] - 2023-09-25 17:37:41

### Changed

- Update PolicyEngine US to 0.479.0

## [1.11.3] - 2023-09-24 03:48:27

### Changed

- Update PolicyEngine US to 0.476.0

## [1.11.2] - 2023-09-24 03:23:52

### Changed

- Update PolicyEngine CANADA to 0.84.0

## [1.11.1] - 2023-09-22 20:12:16

### Changed

- Update PolicyEngine US to 0.474.0

## [1.11.0] - 2023-09-22 13:05:16

### Added

- Support for the enhanced CPS in the US.

## [1.10.99] - 2023-09-21 16:53:16

### Changed

- Update PolicyEngine US to 0.471.1

## [1.10.98] - 2023-09-13 14:32:32

### Added

- /economy regression test

## [1.10.98] - 2023-09-13 11:14:23

### Changed

- Update PolicyEngine US to 0.465.0

## [1.10.97] - 2023-09-12 16:48:01

### Changed

- Update PolicyEngine US to 0.463.0

## [1.10.96] - 2023-09-08 01:39:30

### Changed

- Update PolicyEngine US to 0.462.3

## [1.10.95] - 2023-09-07 19:07:02

### Changed

- Update PolicyEngine US to 0.462.2

## [1.10.94] - 2023-09-07 15:17:33

### Changed

- Update PolicyEngine US to 0.462.1

## [1.10.93] - 2023-09-06 15:01:16

### Changed

- Update PolicyEngine US to 0.460.1

## [1.10.92] - 2023-09-06 12:42:48

### Changed

- M
- a
- n
- u
- a
- l
- l
- y
-  
- a
- d
- d
-  
- r
- e
- c
- o
- r
- d
- s
-  
- t
- o
-  
- h
- o
- u
- s
- e
- h
- o
- l
- d
-  
- a
- n
- d
-  
- p
- o
- l
- i
- c
- y
-  
- t
- a
- b
- l
- e
- s
-  
- f
- o
- r
-  
- b
- a
- c
- k
- -
- e
- n
- d
-  
- t
- e
- s
- t
- i
- n
- g

## [1.10.91] - 2023-09-04 23:54:09

### Changed

- Update PolicyEngine CANADA to 0.83.0

## [1.10.90] - 2023-09-04 23:15:51

### Changed

- Update PolicyEngine US to 0.458.2

## [1.10.89] - 2023-09-04 18:05:45

### Changed

- Update PolicyEngine US to 0.458.0

## [1.10.88] - 2023-09-04 01:43:34

### Changed

- Update PolicyEngine US to 0.456.0

## [1.10.87] - 2023-09-03 14:41:29

### Changed

- Update PolicyEngine US to 0.455.0

## [1.10.86] - 2023-09-03 02:41:31

### Changed

- Update PolicyEngine US to 0.454.0

## [1.10.85] - 2023-09-02 22:48:20

### Changed

- Update PolicyEngine US to 0.453.0

## [1.10.84] - 2023-09-02 21:31:21

### Changed

- Update PolicyEngine US to 0.452.1

## [1.10.83] - 2023-09-02 02:48:40

### Changed

- Update PolicyEngine US to 0.452.0

## [1.10.82] - 2023-09-01 19:39:35

### Changed

- Update PolicyEngine US to 0.451.0

## [1.10.81] - 2023-08-31 22:02:48

### Changed

- Update PolicyEngine US to 0.450.0

## [1.10.80] - 2023-08-30 02:27:21

### Changed

- Update PolicyEngine US to 0.449.0

## [1.10.79] - 2023-08-30 00:03:05

### Changed

- Update PolicyEngine US to 0.447.1

## [1.10.78] - 2023-08-29 20:53:16

### Changed

- Update PolicyEngine US to 0.447.0

## [1.10.77] - 2023-08-29 20:06:27

### Changed

- Update PolicyEngine US to 0.445.0

## [1.10.76] - 2023-08-29 15:56:04

### Changed

- Update PolicyEngine US to 0.444.0

## [1.10.75] - 2023-08-26 20:08:53

### Changed

- Update PolicyEngine US to 0.443.0

## [1.10.74] - 2023-08-25 15:41:43

### Changed

- Update PolicyEngine CANADA to 0.82.0

## [1.10.73] - 2023-08-25 03:10:20

### Changed

- Update PolicyEngine US to 0.442.0

## [1.10.72] - 2023-08-24 21:54:24

### Changed

- Update PolicyEngine CANADA to 0.81.0

## [1.10.71] - 2023-08-24 19:16:59

### Changed

- Update PolicyEngine US to 0.441.0

## [1.10.70] - 2023-08-24 15:32:18

### Changed

- Update PolicyEngine UK to 0.55.2

## [1.10.69] - 2023-08-24 12:38:39

### Changed

- Update PolicyEngine US to 0.439.1

## [1.10.68] - 2023-08-23 12:56:42

### Changed

- Update PolicyEngine US to 0.439.0

## [1.10.67] - 2023-08-22 18:59:00

### Changed

- Update PolicyEngine US to 0.438.0

## [1.10.66] - 2023-08-21 21:00:56

### Changed

- Update PolicyEngine CANADA to 0.80.2

## [1.10.65] - 2023-08-21 20:46:53

### Changed

- Update PolicyEngine US to 0.437.1

## [1.10.64] - 2023-08-21 20:36:03

### Changed

- Update PolicyEngine CANADA to 0.80.1

## [1.10.63] - 2023-08-21 12:47:49

### Changed

- Update PolicyEngine US to 0.437.0

## [1.10.62] - 2023-08-21 04:54:26

### Changed

- Update PolicyEngine US to 0.436.0

## [1.10.61] - 2023-08-20 20:49:09

### Changed

- Update PolicyEngine CANADA to 0.80.0

## [1.10.60] - 2023-08-20 18:25:48

### Changed

- Update PolicyEngine US to 0.432.0

## [1.10.59] - 2023-08-20 13:14:52

### Changed

- Update PolicyEngine US to 0.431.3

## [1.10.58] - 2023-08-19 20:38:46

### Changed

- Update PolicyEngine US to 0.431.2

## [1.10.57] - 2023-08-19 05:27:02

### Changed

- Update PolicyEngine US to 0.431.1

## [1.10.56] - 2023-08-19 00:16:18

### Changed

- Update PolicyEngine US to 0.430.0

## [1.10.55] - 2023-08-18 23:39:39

### Changed

- Update PolicyEngine US to 0.429.1

## [1.10.54] - 2023-08-18 15:44:02

### Changed

- Update PolicyEngine US to 0.428.0

## [1.10.53] - 2023-08-18 04:40:14

### Changed

- Update PolicyEngine US to 0.427.0

## [1.10.52] - 2023-08-18 04:32:40

### Changed

- Update PolicyEngine CANADA to 0.79.0

## [1.10.51] - 2023-08-17 19:10:55

### Changed

- Update PolicyEngine US to 0.426.0

## [1.10.50] - 2023-08-17 18:46:04

### Changed

- Update PolicyEngine US to 0.425.1

## [1.10.49] - 2023-08-17 12:19:48

### Changed

- Update PolicyEngine US to 0.424.1

## [1.10.48] - 2023-08-16 07:20:30

### Changed

- Update PolicyEngine US to 0.424.0

## [1.10.47] - 2023-08-13 16:39:58

### Changed

- Update PolicyEngine US to 0.423.1

## [1.10.46] - 2023-08-12 18:05:10

### Changed

- Update PolicyEngine UK to 0.55.1

## [1.10.45] - 2023-08-11 17:59:47

### Changed

- Update PolicyEngine US to 0.423.0

## [1.10.44] - 2023-08-11 04:47:04

### Changed

- Update PolicyEngine CANADA to 0.76.0

## [1.10.43] - 2023-08-10 02:33:21

### Changed

- Update PolicyEngine UK to 0.55.0

## [1.10.42] - 2023-08-10 02:12:10

### Changed

- Update PolicyEngine US to 0.422.0

## [1.10.41] - 2023-08-10 02:06:24

### Changed

- Update PolicyEngine CANADA to 0.75.0

## [1.10.40] - 2023-08-10 01:21:49

### Changed

- Update PolicyEngine CANADA to 0.74.0

## [1.10.39] - 2023-08-09 23:47:43

### Changed

- Update PolicyEngine US to 0.419.0

## [1.10.38] - 2023-08-09 23:20:10

### Changed

- Update PolicyEngine CANADA to 0.73.0

## [1.10.37] - 2023-08-09 14:18:24

### Changed

- Update PolicyEngine US to 0.417.3

## [1.10.36] - 2023-08-09 13:01:56

### Changed

- Update PolicyEngine US to 0.417.2

## [1.10.35] - 2023-08-08 23:58:41

### Changed

- Update PolicyEngine US to 0.417.1

## [1.10.34] - 2023-08-08 21:29:25

### Changed

- Update PolicyEngine US to 0.417.0

## [1.10.33] - 2023-08-08 17:29:33

### Changed

- Update PolicyEngine US to 0.416.2

## [1.10.32] - 2023-08-08 16:42:14

### Changed

- Update PolicyEngine US to 0.416.1

## [1.10.31] - 2023-08-08 04:47:59

### Changed

- Update PolicyEngine US to 0.416.0

## [1.10.30] - 2023-08-08 01:55:33

### Changed

- Update PolicyEngine CANADA to 0.72.0

## [1.10.29] - 2023-08-08 01:37:47

### Changed

- Update PolicyEngine US to 0.415.0

## [1.10.28] - 2023-08-07 23:16:38

### Changed

- Update PolicyEngine US to 0.411.0

## [1.10.27] - 2023-08-07 18:57:05

### Changed

- Update PolicyEngine US to 0.410.2

## [1.10.26] - 2023-08-07 01:43:03

### Changed

- Update PolicyEngine US to 0.410.1

## [1.10.25] - 2023-08-07 01:29:22

### Changed

- Update PolicyEngine CANADA to 0.71.0

## [1.10.24] - 2023-08-06 22:47:51

### Changed

- Update PolicyEngine US to 0.410.0

## [1.10.23] - 2023-08-06 17:48:35

### Changed

- Update PolicyEngine US to 0.409.3

## [1.10.22] - 2023-08-06 16:20:58

### Changed

- Update PolicyEngine US to 0.409.2

## [1.10.21] - 2023-08-05 21:53:51

### Changed

- Update PolicyEngine US to 0.409.1

## [1.10.20] - 2023-08-05 04:13:06

### Changed

- Update PolicyEngine US to 0.409.0

## [1.10.19] - 2023-08-05 01:02:31

### Changed

- Update PolicyEngine US to 0.408.0

## [1.10.18] - 2023-08-03 06:39:40

### Changed

- Update PolicyEngine US to 0.407.0

## [1.10.17] - 2023-08-03 05:40:18

### Changed

- Update PolicyEngine US to 0.405.0

## [1.10.16] - 2023-08-02 18:20:03

### Changed

- Update PolicyEngine US to 0.403.3

## [1.10.15] - 2023-08-02 14:17:54

### Changed

- Update PolicyEngine US to 0.403.2

## [1.10.14] - 2023-08-02 04:14:44

### Changed

- Update PolicyEngine US to 0.403.1

## [1.10.13] - 2023-08-02 01:44:23

### Changed

- Update PolicyEngine US to 0.403.0

## [1.10.12] - 2023-08-01 01:57:53

### Changed

- Update PolicyEngine US to 0.402.0

## [1.10.11] - 2023-07-31 22:59:44

### Changed

- Update PolicyEngine US to 0.401.5

## [1.10.10] - 2023-07-31 21:06:14

### Changed

- Available US years from {2023,2024,2022} to {2023,2022,2021}.
- Update PolicyEngine US to 0.401.4.

### Fixed

- Include all US states in country.py and alphabetize them.

## [1.10.9] - 2023-07-31 16:22:11

### Changed

- Update PolicyEngine US to 0.401.2

## [1.10.8] - 2023-07-30 17:10:51

### Changed

- Update PolicyEngine US to 0.401.1

## [1.10.7] - 2023-07-28 15:50:30

### Changed

- Update PolicyEngine US to 0.401.0

## [1.10.6] - 2023-07-28 03:59:07

### Changed

- Rename nj_child_tax_credit to nj_ctc in tests, following policyengine-us.

## [1.10.5] - 2023-07-28 02:54:37

### Changed

- Update PolicyEngine US to 0.400.0

## [1.10.4] - 2023-07-28 01:05:20

### Changed

- Update PolicyEngine US to 0.397.0

## [1.10.3] - 2023-07-27 18:40:46

### Changed

- Update PolicyEngine US to 0.396.0

## [1.10.2] - 2023-07-27 13:13:12

### Changed

- Update PolicyEngine US to 0.394.0

## [1.10.1] - 2023-07-27 12:30:32

### Changed

- Update PolicyEngine US to 0.393.0

## [1.10.0] - 2023-07-26 17:15:02

### Changed

- PolicyEngine US bumped to 0.390.0
- Correct state income tax variable used to distinguish State revenues.

## [1.9.30] - 2023-07-25 17:49:15

### Changed

- Update PolicyEngine US to 0.389.1

## [1.9.29] - 2023-07-25 13:09:35

### Changed

- Update PolicyEngine US to 0.388.0

## [1.9.28] - 2023-07-25 10:21:27

### Changed

- Update PolicyEngine UK to 0.54.0

## [1.9.27] - 2023-07-24 17:40:59

### Changed

- Update PolicyEngine US to 0.387.1

## [1.9.26] - 2023-07-22 04:07:48

### Changed

- Update PolicyEngine US to 0.386.0

## [1.9.25] - 2023-07-21 04:17:40

### Changed

- Update PolicyEngine US to 0.380.0

## [1.9.24] - 2023-07-21 03:41:10

### Changed

- Update PolicyEngine US to 0.379.0

## [1.9.23] - 2023-07-20 19:59:47

### Changed

- Update PolicyEngine US to 0.377.1

## [1.9.22] - 2023-07-20 14:50:07

### Changed

- Update PolicyEngine US to 0.373.0

## [1.9.21] - 2023-07-19 19:22:42

### Changed

- Update PolicyEngine CANADA to 0.70.0

## [1.9.20] - 2023-07-19 16:20:35

### Changed

- Update PolicyEngine US to 0.371.0

## [1.9.19] - 2023-07-19 13:39:55

### Changed

- Update PolicyEngine US to 0.370.1

## [1.9.18] - 2023-07-19 00:07:55

### Changed

- Update PolicyEngine US to 0.370.0

## [1.9.17] - 2023-07-18 21:27:24

### Changed

- Update PolicyEngine US to 0.369.0

## [1.9.16] - 2023-07-18 02:30:30

### Changed

- Update PolicyEngine US to 0.368.1

## [1.9.15] - 2023-07-17 17:25:19

### Changed

- Update PolicyEngine UK to 0.53.0

## [1.9.14] - 2023-07-16 21:31:32

### Changed

- Update PolicyEngine US to 0.367.0

## [1.9.13] - 2023-07-16 15:31:30

### Changed

- Update PolicyEngine US to 0.366.0

## [1.9.12] - 2023-07-16 00:58:08

### Changed

- Update PolicyEngine US to 0.365.0

## [1.9.11] - 2023-07-14 08:13:02

### Changed

- Update PolicyEngine US to 0.364.1

## [1.9.10] - 2023-07-13 21:29:52

### Changed

- Update PolicyEngine US to 0.363.0

## [1.9.9] - 2023-07-13 05:28:51

### Changed

- Update PolicyEngine US to 0.362.0

## [1.9.8] - 2023-07-12 12:09:54

### Changed

- Update PolicyEngine US to 0.360.1

## [1.9.7] - 2023-07-10 21:46:04

### Changed

- Update PolicyEngine US to 0.360.0

## [1.9.6] - 2023-07-10 20:20:40

### Fixed

- /economy endpoint was being cached with falsk caching and is breaking functionality, was added by mistake. There was already a different kind of caching for this endpoint that works fine.

## [1.9.5] - 2023-07-10 18:40:06

### Changed

- Update PolicyEngine US to 0.359.1

## [1.9.4] - 2023-07-10 12:55:56

### Changed

- Update PolicyEngine US to 0.359.0

## [1.9.3] - 2023-07-09 21:01:45

### Changed

- Update PolicyEngine UK to 0.52.0

## [1.9.2] - 2023-07-08 15:49:06

### Changed

- Update PolicyEngine US to 0.358.0

## [1.9.1] - 2023-07-06 19:05:11

### Changed

- Update PolicyEngine US to 0.357.1

## [1.9.0] - 2023-07-06 16:44:51

### Changed

- PolicyEngine Israel update to 0.1.0.

## [1.8.0] - 2023-07-06 11:48:31

### Added

- UK program breakdowns.

## [1.7.1] - 2023-07-06 05:37:06

### Changed

- Update PolicyEngine US to 0.357.0

## [1.7.0] - 2023-07-05 16:06:19

### Added

- Israel country starter.

## [1.6.43] - 2023-07-05 15:35:46

### Added

- Flask-Cashing setup against redis, supper simple hashing to identify requests.
- /calculate endpoint is now be cached, thus repeated calls should be really fast.

## [1.6.42] - 2023-07-04 13:08:23

### Changed

- Update PolicyEngine US to 0.356.0

## [1.6.41] - 2023-07-04 11:26:58

### Changed

- Update PolicyEngine US to 0.354.0

## [1.6.40] - 2023-07-04 01:41:28

### Changed

- Update PolicyEngine US to 0.353.0

## [1.6.39] - 2023-07-04 00:32:24

### Changed

- Update PolicyEngine US to 0.352.0

## [1.6.38] - 2023-07-03 15:31:56

### Changed

- Update PolicyEngine US to 0.350.1

## [1.6.37] - 2023-07-03 04:24:45

### Changed

- Update PolicyEngine US to 0.350.0

## [1.6.36] - 2023-07-03 04:07:51

### Changed

- Update PolicyEngine CANADA to 0.69.0

## [1.6.35] - 2023-07-03 02:13:16

### Changed

- Update PolicyEngine US to 0.348.0

## [1.6.34] - 2023-07-02 04:20:22

### Changed

- Update PolicyEngine US to 0.346.2

## [1.6.33] - 2023-06-30 05:58:36

### Changed

- Update PolicyEngine US to 0.346.0

## [1.6.32] - 2023-06-29 20:59:39

### Changed

- Update PolicyEngine US to 0.345.12

## [1.6.31] - 2023-06-29 17:01:22

### Changed

- Update PolicyEngine CANADA to 0.68.0

## [1.6.30] - 2023-06-29 16:35:44

### Changed

- Update PolicyEngine US to 0.345.1

## [1.6.29] - 2023-06-29 14:13:02

### Changed

- Update PolicyEngine US to 0.345.0

## [1.6.28] - 2023-06-29 04:33:22

### Changed

- Update PolicyEngine US to 0.342.0

## [1.6.27] - 2023-06-26 03:06:30

### Changed

- Update PolicyEngine US to 0.341.0

## [1.6.26] - 2023-06-26 02:08:41

### Changed

- Update PolicyEngine US to 0.340.0

## [1.6.25] - 2023-06-24 21:40:15

### Changed

- Update PolicyEngine US to 0.339.1

## [1.6.24] - 2023-06-23 19:00:27

### Changed

- Update PolicyEngine US to 0.339.0

## [1.6.23] - 2023-06-23 03:44:31

### Changed

- Update PolicyEngine US to 0.338.0

## [1.6.22] - 2023-06-22 01:04:05

### Changed

- Update PolicyEngine US to 0.337.1

## [1.6.21] - 2023-06-20 19:57:17

### Changed

- Update PolicyEngine UK to 0.51.1

## [1.6.20] - 2023-06-19 18:45:36

### Changed

- Update PolicyEngine US to 0.335.1

## [1.6.19] - 2023-06-18 10:23:47

### Changed

- Update PolicyEngine UK to 0.51.0

## [1.6.18] - 2023-06-12 15:24:50

### Changed

- Update PolicyEngine US to 0.335.0

## [1.6.17] - 2023-06-08 22:19:10

### Changed

- Update PolicyEngine US to 0.334.0

## [1.6.16] - 2023-06-07 18:23:59

### Changed

- Alter POST to /{country_id}/policy and /{country_id}/household to return 201 instead of 200.

## [1.6.15] - 2023-06-05 09:40:02

### Fixed

- Issues causing errors when running a local debug version (DB query parsing errors).

## [1.6.14] - 2023-06-01 03:31:40

### Changed

- Update PolicyEngine CANADA to 0.67.0

## [1.6.13] - 2023-06-01 00:30:23

### Changed

- Update PolicyEngine US to 0.331.0

## [1.6.12] - 2023-05-31 04:35:03

### Changed

- Update PolicyEngine US to 0.330.1

## [1.6.11] - 2023-05-30 16:37:02

### Changed

- Update PolicyEngine CANADA to 0.66.0

## [1.6.10] - 2023-05-30 16:31:32

### Changed

- Update PolicyEngine US to 0.330.0

## [1.6.9] - 2023-05-30 09:52:41

### Changed

- Add '.yaml' extension to 'test_get_search_malformed_country_id'

## [1.6.8] - 2023-05-30 09:51:44

### Changed

- Added debug-test script to Makefile

## [1.6.7] - 2023-05-29 06:46:58

### Changed

- Update PolicyEngine US to 0.329.3

## [1.6.6] - 2023-05-28 20:58:14

### Changed

- Update PolicyEngine CANADA to 0.65.0

## [1.6.5] - 2023-05-28 17:35:41

### Changed

- Update PolicyEngine US to 0.329.2

## [1.6.4] - 2023-05-28 02:58:36

### Changed

- Update PolicyEngine UK to 0.50.1

## [1.6.3] - 2023-05-27 23:42:52

### Changed

- Update PolicyEngine CANADA to 0.64.0

## [1.6.2] - 2023-05-27 18:24:22

### Changed

- Update PolicyEngine US to 0.329.1

## [1.6.1] - 2023-05-27 17:25:33

### Changed

- Update PolicyEngine US to 0.329.0

## [1.6.0] - 2023-05-27 16:18:12

### Added

- Python 3.10 support by upgrading each country package.

## [1.5.27] - 2023-05-26 19:52:18

### Changed

- Update PolicyEngine CANADA to 0.62.0

## [1.5.26] - 2023-05-25 05:47:07

### Changed

- Update PolicyEngine US to 0.321.0

## [1.5.25] - 2023-05-24 05:01:48

### Changed

- Update PolicyEngine UK to 0.49.1

## [1.5.24] - 2023-05-23 08:22:25

### Changed

- Update PolicyEngine US to 0.320.1

## [1.5.23] - 2023-05-23 05:59:11

### Changed

- Update PolicyEngine CANADA to 0.61.0

## [1.5.22] - 2023-05-23 04:31:15

### Changed

- Update PolicyEngine US to 0.320.0

## [1.5.21] - 2023-05-23 03:50:49

### Changed

- Update PolicyEngine US to 0.319.0

## [1.5.20] - 2023-05-21 12:38:28

### Changed

- Add code to data/data.py to check whether or not app is in debug mode before executing remote db connection

## [1.5.19] - 2023-05-21 12:24:11

### Changed

- Alter /{country_id}/search endpoint to return 404 with malformed country_id

## [1.5.18] - 2023-05-21 12:16:08

### Changed

- Update GitHub actions/checkout from v2 to v3

## [1.5.17] - 2023-05-21 03:19:00

### Changed

- Update PolicyEngine US to 0.318.0

## [1.5.16] - 2023-05-20 15:12:21

### Changed

- Update PolicyEngine CANADA to 0.60.0

## [1.5.15] - 2023-05-18 12:51:41

### Fixed

- Added null check before keys() in household calculations.

## [1.5.14] - 2023-05-18 10:17:15

### Changed

- Update PolicyEngine CANADA to 0.59.0

## [1.5.13] - 2023-05-16 05:04:25

### Changed

- Update PolicyEngine US to 0.317.0

## [1.5.12] - 2023-05-16 03:14:55

### Changed

- Update PolicyEngine US to 0.316.1

## [1.5.11] - 2023-05-12 06:59:29

### Changed

- Updated OpenAPI spec

## [1.5.10] - 2023-05-10 22:41:40

### Changed

- Update PolicyEngine US to 0.316.0

## [1.5.9] - 2023-05-10 20:28:50

### Changed

- Update PolicyEngine CANADA to 0.58.0

## [1.5.8] - 2023-05-08 05:22:06

### Changed

- Update PolicyEngine CANADA to 0.56.0

## [1.5.7] - 2023-05-05 03:08:40

### Changed

- Update PolicyEngine US to 0.314.1

## [1.5.6] - 2023-05-04 19:53:48

### Changed

- Update PolicyEngine US to 0.314.0

## [1.5.5] - 2023-05-04 00:57:08

### Changed

- Update PolicyEngine US to 0.313.0

## [1.5.4] - 2023-05-03 21:55:57

### Changed

- Update PolicyEngine US to 0.311.0

## [1.5.3] - 2023-05-03 04:45:39

### Changed

- Update PolicyEngine CANADA to 0.54.0

## [1.5.2] - 2023-05-01 03:40:47

### Changed

- Update PolicyEngine US to 0.310.1

## [1.5.1] - 2023-05-01 01:46:45

### Changed

- Update PolicyEngine US to 0.310.0

## [1.5.0] - 2023-04-30 18:40:32

### Added

- Debugging statements to track economic impacts better.
- State tax revenue budgetary impacts.

## [1.4.8] - 2023-04-29 21:00:21

### Fixed

- Error handling correctly captures some integrity errors.

## [1.4.7] - 2023-04-28 20:54:59

### Changed

- Update PolicyEngine CANADA to 0.52.0

## [1.4.6] - 2023-04-28 03:51:32

### Changed

- Update PolicyEngine CANADA to 0.50.0

## [1.4.5] - 2023-04-28 03:34:10

### Changed

- Update PolicyEngine US to 0.307.0

## [1.4.4] - 2023-04-28 03:18:58

### Changed

- Update PolicyEngine CANADA to 0.49.0

## [1.4.3] - 2023-04-27 02:10:18

### Changed

- Update PolicyEngine US to 0.303.0

## [1.4.2] - 2023-04-26 13:35:39

### Changed

- Update PolicyEngine US to 0.302.0

## [1.4.1] - 2023-04-26 05:37:13

### Changed

- Update PolicyEngine US to 0.301.2

## [1.4.0] - 2023-04-25 15:36:37

### Added

- NYC region option for US economic impacts.

## [1.3.10] - 2023-04-24 17:58:57

### Fixed

- EndBug/add-and-commit updated to remove git commit warnings.

## [1.3.9] - 2023-04-24 14:21:57

### Changed

- Update PolicyEngine UK to 0.48.0

## [1.3.8] - 2023-04-24 12:31:11

### Changed

- Update PolicyEngine UK to 0.46.0

## [1.3.7] - 2023-04-24 05:53:25

### Changed

- Update PolicyEngine CANADA to 0.47.1

## [1.3.6] - 2023-04-22 16:57:44

### Changed

- Update PolicyEngine US to 0.299.0

## [1.3.5] - 2023-04-22 02:11:15

### Changed

- Update PolicyEngine US to 0.298.0

## [1.3.4] - 2023-04-21 16:08:03

### Changed

- Update PolicyEngine US to 0.297.0

## [1.3.3] - 2023-04-21 13:08:28

### Changed

- Update PolicyEngine us to 0.296.0

## [1.3.2] - 2023-04-21 10:31:05

### Added

- OpenAPI v3 specification.

## [1.3.1] - 2023-04-20 16:12:11

### Changed

- Update PolicyEngine us to 0.295.1

## [1.3.0] - 2023-04-19 13:27:05

### Changed

- PolicyEngine Nigeria bumped to 0.5.1.

## [1.2.5] - 2023-04-19 04:09:56

### Changed

- Update PolicyEngine canada to 0.47.0

## [1.2.4] - 2023-04-18 01:04:35

### Changed

- Update PolicyEngine canada to 0.46.0

## [1.2.3] - 2023-04-17 15:58:45

### Changed

- Update PolicyEngine us to 0.295.0

## [1.2.2] - 2023-04-17 00:12:13

### Changed

- Update PolicyEngine us to 0.294.0

## [1.2.1] - 2023-04-16 14:01:29

### Fixed

- Policy re-labelling is now working correctly.

## [1.2.0] - 2023-04-15 11:39:17

### Added

- Poverty racial breakdowns for the US.

## [1.1.7] - 2023-04-15 08:51:54

### Changed

- Update PolicyEngine uk to 0.45.1

## [1.1.6] - 2023-04-15 03:28:59

### Changed

- Update PolicyEngine us to 0.289.0

## [1.1.5] - 2023-04-14 10:19:47

### Changed

- Update PolicyEngine us to 0.286.2

## [1.1.4] - 2023-04-13 03:46:26

### Changed

- Update PolicyEngine us to 0.286.0

## [1.1.3] - 2023-04-12 19:34:47

### Fixed

- Bug causing zeroed out baseline household values.

## [1.1.2] - 2023-04-12 10:01:08

### Fixed

- Economic impact runtimes cut down by 9 seconds.

## [1.1.1] - 2023-04-12 09:20:43

### Changed

- Performance improvements

## [1.1.0] - 2023-04-11 22:40:05

### Added

- /search endpoint for variables and parameters.

## [1.0.7] - 2023-04-11 20:16:23

### Changed

- Update PolicyEngine us to 0.285.1

## [1.0.6] - 2023-04-11 05:00:41

### Changed

- Update PolicyEngine us to 0.285.0

## [1.0.5] - 2023-04-10 22:00:53

### Changed

- Update PolicyEngine us to 0.282.0

## [1.0.4] - 2023-04-10 03:45:20

### Changed

- Update PolicyEngine us to 0.281.0

## [1.0.3] - 2023-04-08 12:51:41

### Changed

- Update PolicyEngine us to 0.280.0

## [1.0.2] - 2023-04-07 17:24:42

### Changed

- Update PolicyEngine us to 0.279.0

## [1.0.1] - 2023-04-07 13:06:13

### Added

- Added missing `redis` Python dependency.

## [1.0.0] - 2023-04-07 11:34:18

### Changed

- Use redis server workers to process jobs in a more standardised way.
- Combine main and compute servers into a single server.

## [0.13.25] - 2023-04-06 18:42:39

### Changed

- Bump policyengine-us to 0.278.0

## [0.13.24] - 2023-04-06 14:19:38

### Changed

- Bump policyengine-us to 0.277.0

## [0.13.23] - 2023-04-06 04:17:45

### Changed

- Bump policyengine-canada to 0.45.0

## [0.13.22] - 2023-04-05 17:17:50

### Changed

- Bump policyengine-us to 0.276.0

## [0.13.21] - 2023-04-05 03:28:24

### Changed

- Bump policyengine-us to 0.275.0

## [0.13.20] - 2023-04-04 14:37:18

### Changed

- Bump policyengine-us to 0.273.0

## [0.13.19] - 2023-04-04 04:49:17

### Changed

- Bump policyengine-us to 0.271.0

## [0.13.18] - 2023-04-03 17:43:08

### Changed

- Bump policyengine-us to 0.268.0

## [0.13.17] - 2023-04-03 16:26:44

### Changed

- Bump policyengine-us to 0.267.0

## [0.13.16] - 2023-04-02 20:56:40

### Changed

- Bump policyengine-us to 0.266.0

## [0.13.15] - 2023-04-02 02:42:16

### Changed

- Bump policyengine-us to 0.264.0

## [0.13.14] - 2023-04-01 15:35:04

### Changed

- Bump policyengine-us to 0.263.5

## [0.13.13] - 2023-04-01 09:51:26

### Changed

- Bump policyengine-uk to 0.45.0

## [0.13.12] - 2023-03-31 06:50:42

### Changed

- Bump policyengine-us to 0.263.4

## [0.13.11] - 2023-03-30 21:54:35

### Changed

- Bump policyengine-us to 0.263.3

## [0.13.10] - 2023-03-30 18:23:20

### Changed

- Bump policyengine-us to 0.263.2

## [0.13.9] - 2023-03-30 15:00:19

### Changed

- Bump policyengine-uk to 0.44.3

## [0.13.8] - 2023-03-30 05:26:32

### Changed

- Bump policyengine-us to 0.263.1

## [0.13.7] - 2023-03-30 04:29:37

### Changed

- Bump policyengine-us to 0.263.0

## [0.13.6] - 2023-03-30 02:39:15

### Changed

- Bump policyengine-us to 0.262.0

## [0.13.5] - 2023-03-30 01:38:20

### Changed

- Bump policyengine-canada to 0.44.0

## [0.13.4] - 2023-03-29 23:53:23

### Changed

- Bump policyengine-us to 0.261.1

## [0.13.3] - 2023-03-29 12:36:32

### Changed

- Bump policyengine-uk to 0.44.2

## [0.13.2] - 2023-03-29 04:43:52

### Changed

- Bump policyengine-us to 0.260.0

## [0.13.1] - 2023-03-28 23:06:53

### Fixed

- OpenAI API key included in API environments.

## [0.13.0] - 2023-03-28 22:25:38

### Added

- /analysis endpoint for policy analyses by GPT-4.

## [0.12.4] - 2023-03-28 03:57:32

### Changed

- Bump policyengine-canada to 0.43.0

## [0.12.3] - 2023-03-27 21:43:16

### Changed

- Bump policyengine-us to 0.259.0

## [0.12.2] - 2023-03-26 00:58:55

### Fixed

- Bumped UK system.

## [0.12.1] - 2023-03-26 00:21:42

### Fixed

- UK microsimulation runs download the correct data.

## [0.12.0] - 2023-03-25 16:34:24

### Changed

- Country packages updated.

## [0.11.18] - 2023-03-22 01:10:33

### Changed

- Server sizes increased to 3x CPU/18GB RAM

## [0.11.17] - 2023-03-21 01:05:37

### Changed

- Bump policyengine-us to 0.251.1

## [0.11.16] - 2023-03-20 16:02:46

### Changed

- Bump policyengine-us to 0.251.0

## [0.11.15] - 2023-03-20 14:15:31

### Changed

- Bump policyengine-canada to 0.42.2

## [0.11.14] - 2023-03-20 05:30:25

### Changed

- Bump policyengine-us to 0.250.0

## [0.11.13] - 2023-03-19 22:56:28

### Fixed

- API deployment timeout increased.

## [0.11.12] - 2023-03-19 16:51:00

### Changed

- Bump policyengine-us to 0.248.0

## [0.11.11] - 2023-03-18 05:55:38

### Changed

- Bump policyengine-us to 0.247.0

## [0.11.10] - 2023-03-15 11:50:35

### Changed

- Bump policyengine-uk to 0.43.0

## [0.11.9] - 2023-03-14 23:14:23

### Changed

- Bump policyengine-canada to 0.42.1

## [0.11.8] - 2023-03-14 21:24:10

### Changed

- Bump policyengine-us to 0.243.0
- Bump policyengine-uk to 0.42.1

## [0.11.7] - 2023-03-13 21:42:38

### Changed

- Bump policyengine-us to 0.241.0

## [0.11.6] - 2023-03-13 02:07:52

### Changed

- Bump policyengine-us to 0.240.0

## [0.11.5] - 2023-03-12 20:28:43

### Changed

- Bump policyengine-us to 0.239.1

## [0.11.4] - 2023-03-11 14:06:40

### Changed

- Bump policyengine-us to 0.238.1

## [0.11.3] - 2023-03-11 04:06:45

### Changed

- Bump policyengine-us to 0.238.0

## [0.11.2] - 2023-03-10 23:58:53

### Changed

- Bump policyengine-us to 0.237.1

## [0.11.1] - 2023-03-10 12:07:43

### Fixed

- Bug causing an error when returning the available API versions for economic impacts.

## [0.11.0] - 2023-03-09 20:53:00

### Added

- Per-package version labelling.

## [0.10.3] - 2023-03-09 16:45:30

### Changed

- Bump policyengine-us to 0.234.0

## [0.10.2] - 2023-03-08 22:47:20

### Changed

- Bump policyengine-us to 0.231.2

## [0.10.1] - 2023-03-08 17:29:42

### Changed

- Bump policyengine-us to 0.231.1

## [0.10.0] - 2023-03-08 16:43:27

### Added

- Gender poverty breakdowns.

## [0.9.22] - 2023-03-08 13:49:47

### Changed

- Bump policyengine-us to 0.230.1

## [0.9.21] - 2023-03-07 22:42:56

### Changed

- Bump policyengine-us to 0.230.0

## [0.9.20] - 2023-03-07 14:51:27

### Changed

- Bump policyengine-us to 0.229.0

## [0.9.19] - 2023-03-07 07:17:36

### Changed

- Bump policyengine-us to 0.228.0

## [0.9.18] - 2023-03-07 04:12:26

### Changed

- Bump policyengine-us to 0.227.1

## [0.9.17] - 2023-03-06 18:56:56

### Changed

- Bump policyengine-us to 0.227.0

## [0.9.16] - 2023-03-06 00:08:40

### Changed

- Bump policyengine-us to 0.226.0

## [0.9.15] - 2023-03-04 23:03:18

### Changed

- Bump policyengine-us to 0.225.0

## [0.9.14] - 2023-03-04 00:28:26

### Changed

- Bump policyengine-uk to 0.42.0

## [0.9.13] - 2023-03-03 23:59:10

### Changed

- Bump policyengine-us to 0.224.1

## [0.9.12] - 2023-03-03 22:52:11

### Changed

- Bump policyengine-us to 0.224.0

## [0.9.11] - 2023-03-02 22:16:32

### Changed

- Bump policyengine-us to 0.223.0

## [0.9.10] - 2023-03-02 12:13:37

### Changed

- Bump policyengine-uk to 0.41.11

## [0.9.9] - 2023-03-02 03:27:22

### Changed

- Bump policyengine-us to 0.222.1

## [0.9.8] - 2023-03-01 02:03:27

### Changed

- Bump policyengine-us to 0.222.0

## [0.9.7] - 2023-02-28 06:02:45

### Changed

- Bump policyengine-us to 0.220.5

## [0.9.6] - 2023-02-28 05:32:03

### Changed

- Bump policyengine-canada to 0.42.0

## [0.9.5] - 2023-02-27 17:41:36

### Changed

- Bump policyengine-us to 0.220.4

## [0.9.4] - 2023-02-27 17:15:05

### Changed

- Bump policyengine-uk to 0.41.9

## [0.9.3] - 2023-02-27 15:54:05

### Changed

- Bump policyengine-uk to 0.41.7

## [0.9.2] - 2023-02-27 15:45:32

### Changed

- Reduced CPU counts by half.

## [0.9.1] - 2023-02-27 01:09:22

### Changed

- Bump policyengine-us to 0.220.3

## [0.9.0] - 2023-02-25 13:33:17

### Added

- UK wealth decile charts.

## [0.8.19] - 2023-02-24 15:17:14

### Changed

- Bump policyengine-us to 0.220.2

## [0.8.18] - 2023-02-23 21:22:55

### Changed

- Bump policyengine-canada to 0.40.0

## [0.8.17] - 2023-02-23 15:51:55

### Changed

- Bump policyengine-canada to 0.39.0

## [0.8.16] - 2023-02-23 15:20:41

### Changed

- Bump policyengine-us to 0.220.1

## [0.8.15] - 2023-02-19 06:30:38

### Changed

- Bump policyengine-us to 0.219.0

## [0.8.14] - 2023-02-17 05:49:09

### Changed

- Bump policyengine-us to 0.218.0

## [0.8.13] - 2023-02-17 04:57:13

### Changed

- Bump policyengine-us to 0.217.1

## [0.8.12] - 2023-02-17 00:19:06

### Changed

- Bump policyengine-us to 0.217.0

## [0.8.11] - 2023-02-16 23:26:53

### Changed

- Bump policyengine-us to 0.216.0

## [0.8.10] - 2023-02-14 22:11:05

### Changed

- Bump policyengine-us to 0.215.1

## [0.8.9] - 2023-02-14 05:25:20

### Changed

- Bump policyengine-us to 0.214.4

## [0.8.8] - 2023-02-14 02:13:09

### Changed

- Bump policyengine-canada to 0.38.1

## [0.8.7] - 2023-02-14 01:27:14

### Changed

- Bump policyengine-us to 0.214.2

## [0.8.6] - 2023-02-13 01:22:44

### Changed

- Bump policyengine-us to 0.214.1

## [0.8.5] - 2023-02-12 20:30:54

### Changed

- Bump policyengine-us to 0.214.0

## [0.8.4] - 2023-02-12 02:22:28

### Changed

- Bump policyengine-canada to 0.38.0

## [0.8.3] - 2023-02-11 15:17:04

### Added

- Economy options to enable NG's policy editor.

## [0.8.2] - 2023-02-11 15:02:33

### Changed

- Bump policyengine-us to 0.213.4

## [0.8.1] - 2023-02-11 14:11:31

### Changed

- Updated PolicyEngine-NG.

## [0.8.0] - 2023-02-11 13:30:36

### Added

- PolicyEngine Nigeria.

## [0.7.30] - 2023-02-10 16:43:19

### Changed

- Bump policyengine-us to 0.213.3

## [0.7.29] - 2023-02-10 04:51:38

### Changed

- Bump policyengine-canada to 0.36.0

## [0.7.28] - 2023-02-10 04:38:09

### Changed

- Bump policyengine-us to 0.213.2

## [0.7.27] - 2023-02-10 03:55:05

### Changed

- Bump policyengine-canada to 0.35.0

## [0.7.26] - 2023-02-09 00:32:55

### Changed

- Bump policyengine-us to 0.213.1

## [0.7.25] - 2023-02-08 04:47:41

### Changed

- Bump policyengine-us to 0.213.0

## [0.7.24] - 2023-02-08 04:02:04

### Changed

- Bump policyengine-canada to 0.33.0

## [0.7.23] - 2023-02-07 20:38:54

### Fixed

- A bug causing zero-parameter reforms to not update.

## [0.7.22] - 2023-02-07 20:15:43

### Fixed

- Bug causing some parameters to be incorrectly parsed as strings.

## [0.7.21] - 2023-02-07 05:47:10

### Changed

- Bump policyengine-us to 0.211.1

## [0.7.20] - 2023-02-06 22:03:16

### Changed

- Bump policyengine-us to 0.211.0

## [0.7.19] - 2023-02-05 18:06:59

### Changed

- Bump policyengine-us to 0.210.1

## [0.7.18] - 2023-02-04 21:51:21

### Changed

- Bump policyengine-canada to 0.32.0

## [0.7.17] - 2023-02-04 03:53:22

### Changed

- Bump policyengine-us to 0.209.3

## [0.7.16] - 2023-02-03 15:48:13

### Changed

- Bump policyengine-us to 0.209.2

## [0.7.15] - 2023-02-02 17:07:41

### Changed

- Bump policyengine-us to 0.208.0

## [0.7.14] - 2023-02-02 15:16:16

### Changed

- Bump policyengine-canada to 0.31.0

## [0.7.13] - 2023-02-02 12:09:24

### Fixed

- Bug causing state taxes to be frozen in all cases.

## [0.7.12] - 2023-02-02 00:38:48

### Changed

- Bump policyengine-us to 0.207.3

## [0.7.11] - 2023-02-01 04:25:51

### Changed

- Bump policyengine-us to 0.207.2

## [0.7.10] - 2023-02-01 00:59:41

### Changed

- Bump policyengine-us to 0.207.1

## [0.7.9] - 2023-01-31 23:47:18

### Changed

- Bump policyengine-us to 0.207.0

## [0.7.8] - 2023-01-31 19:14:58

### Changed

- Bump policyengine-us to 0.205.3

## [0.7.7] - 2023-01-31 18:49:17

### Changed

- Bump policyengine-canada to 0.30.0

## [0.7.6] - 2023-01-31 17:51:10

### Changed

- Bump policyengine-us to 0.205.1

## [0.7.5] - 2023-01-31 01:21:40

### Changed

- Bump policyengine-canada to 0.29.0

## [0.7.4] - 2023-01-29 08:27:28

### Fixed

- Bug affecting some household reform impacts.

## [0.7.3] - 2023-01-29 03:33:18

### Changed

- Bump policyengine-us to 0.203.10

## [0.7.2] - 2023-01-28 16:15:45

### Changed

- Core bumped.

## [0.7.1] - 2023-01-28 03:23:35

### Changed

- Bump policyengine-canada to 0.27.1

## [0.7.0] - 2023-01-27 23:17:23

### Added

- Performance improvements for the Households API (caching, mostly).

## [0.6.10] - 2023-01-27 13:13:59

### Changed

- Bump policyengine-uk to 0.41.2

## [0.6.9] - 2023-01-27 10:06:09

### Changed

- Bump policyengine-uk to 0.41.1

## [0.6.8] - 2023-01-26 20:27:31

### Changed

- Bump policyengine-uk to 0.41.0

## [0.6.7] - 2023-01-25 21:56:55

### Changed

- Bump policyengine-uk to 0.40.0

## [0.6.6] - 2023-01-25 20:34:54

### Changed

- Bump policyengine-us to 0.203.8

## [0.6.5] - 2023-01-25 10:27:08

### Fixed

- UK microsimulation outputs.

## [0.6.4] - 2023-01-24 16:35:50

### Fixed

- US national impacts freeze State tax as reported.
- Erroring reform impacts return an error message and don't just repeat endlessly.

## [0.6.3] - 2023-01-23 18:57:17

### Fixed

- /calculate endpoints return under the results key.

## [0.6.2] - 2023-01-22 14:48:37

### Changed

- /calculate endpoint runtime cut by around 70%.

## [0.6.1] - 2023-01-20 17:35:47

### Changed

- Bump policyengine-canada to 0.23.0

## [0.6.0] - 2023-01-19 23:29:37

### Changed

- UK and US systems updated.

## [0.5.7] - 2023-01-16 20:33:01

### Changed

- Bump policyengine-us to 0.200.7

## [0.5.6] - 2023-01-12 21:07:37

### Fixed

- Poverty impacts in non-country states.

## [0.5.5] - 2023-01-12 00:36:18

### Changed

- GCP instance counts increased.
- Metadata added for modelled policies.

## [0.5.4] - 2023-01-11 12:38:16

### Added

- Tools to manage policy data from the dashboard.

## [0.5.3] - 2023-01-11 06:21:45

### Changed

- Bump policyengine-uk to 0.38.6

## [0.5.2] - 2023-01-11 06:16:05

### Changed

- Bump policyengine-us to 0.199.6

## [0.5.1] - 2023-01-06 12:43:44

### Fixed

- Variable errors now gracefully handled.

## [0.5.0] - 2023-01-06 11:39:50

### Changed

- Made 2023 the default US simulation year.

## [0.4.2] - 2023-01-03 23:58:16

### Changed

- UK and Canada systems patch-bumped.

## [0.4.1] - 2023-01-03 23:34:13

### Changed

- PolicyEngine US bumped.

## [0.4.0] - 2023-01-03 22:23:44

### Added

- PolicyEngine Canada.

## [0.3.6] - 2022-12-30 17:22:06

### Changed

- Bump policyengine-uk to 0.38.2

## [0.3.5] - 2022-12-30 13:01:48

### Fixed

- Bug where policy reforms changing zeros to fractions were ignored in population impacts.

## [0.3.4] - 2022-12-29 22:28:31

### Fixed

- Population impacts now compute.

## [0.3.3] - 2022-12-29 16:48:25

### Fixed

- Bug where the population impacts would sometimes be killed.

## [0.3.2] - 2022-12-28 23:50:42

### Changed

- Bump policyengine-us to 0.194.3

## [0.3.1] - 2022-12-28 23:47:33

### Changed

- Bump policyengine-uk to 0.38.1

## [0.3.0] - 2022-12-28 21:05:16

### Added

- Deep poverty impacts.

## [0.2.5] - 2022-12-28 18:47:45

### Changed

- Bump policyengine-us to 0.194.2

## [0.2.4] - 2022-12-28 16:36:04

### Added

- Error handling inside error handling.

## [0.2.3] - 2022-12-28 14:45:10

### Fixed

- Negative income handling in the intra-decile chart.

## [0.2.2] - 2022-12-28 12:02:47

### Added

- Error handling and logging.

## [0.2.1] - 2022-12-28 03:50:35

### Changed

- Bump policyengine-uk to 0.38.0

## [0.2.0] - 2022-12-27 22:34:48

### Added

- Error handling for household and economy computations.

## [0.1.12] - 2022-12-27 20:02:12

### Changed

- Bump policyengine-us to 0.194.1

## [0.1.11] - 2022-12-27 12:35:48

### Changed

- Bump policyengine-us to 0.193.1

## [0.1.10] - 2022-12-26 21:01:00

### Changed

- Bump policyengine-us to 0.193.0

## [0.1.9] - 2022-12-25 21:24:14

### Fixed

- Bug causing US impacts to fail.

## [0.1.8] - 2022-12-25 20:21:17

### Fixed

- Bug preventing Compute API runtimes starting.

## [0.1.7] - 2022-12-24 10:28:28

### Fixed

- Bug affecting refundable credit reforms for State filters.

## [0.1.6] - 2022-12-23 18:04:50

### Fixed

- Bug affecting refundable credit reforms for State filters.

## [0.1.5] - 2022-12-20 23:01:56

### Changed

- Bump policyengine-uk to 0.37.6

## [0.1.4] - 2022-12-20 18:50:29

### Fixed

- Updates to the version number clear the visible reform impact database.

## [0.1.3] - 2022-12-20 17:21:07

### Changed

- Bump policyengine-us to 0.190.3

## [0.1.2] - 2022-12-20 15:03:17

### Changed

- Updated PolicyEngine US to 0.190.2.

## [0.1.1] - 2022-12-19 16:29:27

### Added

- Versioning.

## [0.1.0] - 2022-12-19 00:00:00

### Added

- Initial API.



[3.38.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.38.0...3.38.1
[3.38.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.37.0...3.38.0
[3.37.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.36.0...3.37.0
[3.36.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.35.4...3.36.0
[3.35.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.35.3...3.35.4
[3.35.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.35.2...3.35.3
[3.35.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.35.1...3.35.2
[3.35.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.35.0...3.35.1
[3.35.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.34.3...3.35.0
[3.34.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.34.2...3.34.3
[3.34.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.34.1...3.34.2
[3.34.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.34.0...3.34.1
[3.34.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.6...3.34.0
[3.33.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.5...3.33.6
[3.33.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.4...3.33.5
[3.33.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.3...3.33.4
[3.33.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.2...3.33.3
[3.33.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.1...3.33.2
[3.33.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.33.0...3.33.1
[3.33.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.32.0...3.33.0
[3.32.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.31.1...3.32.0
[3.31.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.31.0...3.31.1
[3.31.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.30.4...3.31.0
[3.30.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.30.3...3.30.4
[3.30.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.30.2...3.30.3
[3.30.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.30.1...3.30.2
[3.30.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.30.0...3.30.1
[3.30.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.29.3...3.30.0
[3.29.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.29.2...3.29.3
[3.29.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.29.1...3.29.2
[3.29.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.29.0...3.29.1
[3.29.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.22...3.29.0
[3.28.22]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.21...3.28.22
[3.28.21]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.20...3.28.21
[3.28.20]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.19...3.28.20
[3.28.19]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.18...3.28.19
[3.28.18]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.17...3.28.18
[3.28.17]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.16...3.28.17
[3.28.16]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.15...3.28.16
[3.28.15]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.14...3.28.15
[3.28.14]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.13...3.28.14
[3.28.13]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.12...3.28.13
[3.28.12]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.11...3.28.12
[3.28.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.10...3.28.11
[3.28.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.9...3.28.10
[3.28.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.8...3.28.9
[3.28.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.7...3.28.8
[3.28.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.6...3.28.7
[3.28.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.5...3.28.6
[3.28.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.4...3.28.5
[3.28.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.3...3.28.4
[3.28.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.2...3.28.3
[3.28.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.1...3.28.2
[3.28.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.28.0...3.28.1
[3.28.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.14...3.28.0
[3.27.14]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.13...3.27.14
[3.27.13]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.12...3.27.13
[3.27.12]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.11...3.27.12
[3.27.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.10...3.27.11
[3.27.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.9...3.27.10
[3.27.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.8...3.27.9
[3.27.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.7...3.27.8
[3.27.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.6...3.27.7
[3.27.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.5...3.27.6
[3.27.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.4...3.27.5
[3.27.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.3...3.27.4
[3.27.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.2...3.27.3
[3.27.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.1...3.27.2
[3.27.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.27.0...3.27.1
[3.27.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.26.5...3.27.0
[3.26.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.26.4...3.26.5
[3.26.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.26.3...3.26.4
[3.26.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.26.2...3.26.3
[3.26.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.26.1...3.26.2
[3.26.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.26.0...3.26.1
[3.26.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.17...3.26.0
[3.25.17]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.16...3.25.17
[3.25.16]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.15...3.25.16
[3.25.15]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.14...3.25.15
[3.25.14]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.13...3.25.14
[3.25.13]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.12...3.25.13
[3.25.12]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.11...3.25.12
[3.25.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.10...3.25.11
[3.25.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.9...3.25.10
[3.25.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.8...3.25.9
[3.25.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.7...3.25.8
[3.25.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.6...3.25.7
[3.25.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.5...3.25.6
[3.25.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.4...3.25.5
[3.25.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.3...3.25.4
[3.25.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.2...3.25.3
[3.25.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.1...3.25.2
[3.25.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.25.0...3.25.1
[3.25.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.24.1...3.25.0
[3.24.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.24.0...3.24.1
[3.24.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.23.4...3.24.0
[3.23.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.23.3...3.23.4
[3.23.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.23.2...3.23.3
[3.23.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.23.1...3.23.2
[3.23.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.23.0...3.23.1
[3.23.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.17...3.23.0
[3.22.17]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.16...3.22.17
[3.22.16]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.15...3.22.16
[3.22.15]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.14...3.22.15
[3.22.14]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.13...3.22.14
[3.22.13]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.12...3.22.13
[3.22.12]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.11...3.22.12
[3.22.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.10...3.22.11
[3.22.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.9...3.22.10
[3.22.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.8...3.22.9
[3.22.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.7...3.22.8
[3.22.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.6...3.22.7
[3.22.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.5...3.22.6
[3.22.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.4...3.22.5
[3.22.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.3...3.22.4
[3.22.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.2...3.22.3
[3.22.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.1...3.22.2
[3.22.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.22.0...3.22.1
[3.22.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.21.1...3.22.0
[3.21.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.21.0...3.21.1
[3.21.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.8...3.21.0
[3.20.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.7...3.20.8
[3.20.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.6...3.20.7
[3.20.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.5...3.20.6
[3.20.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.4...3.20.5
[3.20.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.3...3.20.4
[3.20.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.2...3.20.3
[3.20.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.1...3.20.2
[3.20.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.20.0...3.20.1
[3.20.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.19.5...3.20.0
[3.19.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.19.4...3.19.5
[3.19.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.19.3...3.19.4
[3.19.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.19.2...3.19.3
[3.19.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.19.1...3.19.2
[3.19.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.19.0...3.19.1
[3.19.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.18.4...3.19.0
[3.18.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.18.3...3.18.4
[3.18.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.18.2...3.18.3
[3.18.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.18.1...3.18.2
[3.18.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.18.0...3.18.1
[3.18.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.6...3.18.0
[3.17.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.5...3.17.6
[3.17.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.4...3.17.5
[3.17.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.3...3.17.4
[3.17.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.2...3.17.3
[3.17.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.1...3.17.2
[3.17.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.17.0...3.17.1
[3.17.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.6...3.17.0
[3.16.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.5...3.16.6
[3.16.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.4...3.16.5
[3.16.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.3...3.16.4
[3.16.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.2...3.16.3
[3.16.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.1...3.16.2
[3.16.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.16.0...3.16.1
[3.16.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.7...3.16.0
[3.15.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.6...3.15.7
[3.15.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.5...3.15.6
[3.15.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.4...3.15.5
[3.15.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.3...3.15.4
[3.15.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.2...3.15.3
[3.15.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.1...3.15.2
[3.15.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.15.0...3.15.1
[3.15.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.8...3.15.0
[3.14.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.7...3.14.8
[3.14.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.6...3.14.7
[3.14.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.5...3.14.6
[3.14.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.4...3.14.5
[3.14.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.3...3.14.4
[3.14.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.2...3.14.3
[3.14.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.1...3.14.2
[3.14.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.14.0...3.14.1
[3.14.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.13.4...3.14.0
[3.13.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.13.3...3.13.4
[3.13.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.13.2...3.13.3
[3.13.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.13.1...3.13.2
[3.13.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.13.0...3.13.1
[3.13.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.12...3.13.0
[3.12.12]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.11...3.12.12
[3.12.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.10...3.12.11
[3.12.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.9...3.12.10
[3.12.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.8...3.12.9
[3.12.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.7...3.12.8
[3.12.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.6...3.12.7
[3.12.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.5...3.12.6
[3.12.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.4...3.12.5
[3.12.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.3...3.12.4
[3.12.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.2...3.12.3
[3.12.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.1...3.12.2
[3.12.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.12.0...3.12.1
[3.12.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.11...3.12.0
[3.11.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.10...3.11.11
[3.11.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.9...3.11.10
[3.11.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.8...3.11.9
[3.11.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.7...3.11.8
[3.11.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.6...3.11.7
[3.11.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.5...3.11.6
[3.11.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.4...3.11.5
[3.11.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.3...3.11.4
[3.11.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.2...3.11.3
[3.11.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.1...3.11.2
[3.11.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.11.0...3.11.1
[3.11.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.6...3.11.0
[3.10.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.5...3.10.6
[3.10.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.4...3.10.5
[3.10.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.3...3.10.4
[3.10.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.2...3.10.3
[3.10.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.1...3.10.2
[3.10.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.10.0...3.10.1
[3.10.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.9...3.10.0
[3.9.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.8...3.9.9
[3.9.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.7...3.9.8
[3.9.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.6...3.9.7
[3.9.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.5...3.9.6
[3.9.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.4...3.9.5
[3.9.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.3...3.9.4
[3.9.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.2...3.9.3
[3.9.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.1...3.9.2
[3.9.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.9.0...3.9.1
[3.9.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.6...3.9.0
[3.8.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.5...3.8.6
[3.8.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.4...3.8.5
[3.8.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.3...3.8.4
[3.8.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.2...3.8.3
[3.8.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.1...3.8.2
[3.8.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.8.0...3.8.1
[3.8.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.14...3.8.0
[3.7.14]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.13...3.7.14
[3.7.13]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.12...3.7.13
[3.7.12]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.11...3.7.12
[3.7.11]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.10...3.7.11
[3.7.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.9...3.7.10
[3.7.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.8...3.7.9
[3.7.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.7...3.7.8
[3.7.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.6...3.7.7
[3.7.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.5...3.7.6
[3.7.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.4...3.7.5
[3.7.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.3...3.7.4
[3.7.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.2...3.7.3
[3.7.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.1...3.7.2
[3.7.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.7.0...3.7.1
[3.7.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.10...3.7.0
[3.6.10]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.9...3.6.10
[3.6.9]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.8...3.6.9
[3.6.8]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.7...3.6.8
[3.6.7]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.6...3.6.7
[3.6.6]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.5...3.6.6
[3.6.5]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.4...3.6.5
[3.6.4]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.3...3.6.4
[3.6.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.2...3.6.3
[3.6.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.1...3.6.2
[3.6.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.6.0...3.6.1
[3.6.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.5.1...3.6.0
[3.5.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.5.0...3.5.1
[3.5.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.4.0...3.5.0
[3.4.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.3.3...3.4.0
[3.3.3]: https://github.com/PolicyEngine/policyengine-api/compare/3.3.2...3.3.3
[3.3.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.3.1...3.3.2
[3.3.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.3.0...3.3.1
[3.3.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.2.1...3.3.0
[3.2.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.2.0...3.2.1
[3.2.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.1.2...3.2.0
[3.1.2]: https://github.com/PolicyEngine/policyengine-api/compare/3.1.1...3.1.2
[3.1.1]: https://github.com/PolicyEngine/policyengine-api/compare/3.1.0...3.1.1
[3.1.0]: https://github.com/PolicyEngine/policyengine-api/compare/3.0.0...3.1.0
[3.0.0]: https://github.com/PolicyEngine/policyengine-api/compare/2.3.4...3.0.0
[2.3.4]: https://github.com/PolicyEngine/policyengine-api/compare/2.3.3...2.3.4
[2.3.3]: https://github.com/PolicyEngine/policyengine-api/compare/2.3.2...2.3.3
[2.3.2]: https://github.com/PolicyEngine/policyengine-api/compare/2.3.1...2.3.2
[2.3.1]: https://github.com/PolicyEngine/policyengine-api/compare/2.3.0...2.3.1
[2.3.0]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.25...2.3.0
[2.2.25]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.24...2.2.25
[2.2.24]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.23...2.2.24
[2.2.23]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.22...2.2.23
[2.2.22]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.21...2.2.22
[2.2.21]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.20...2.2.21
[2.2.20]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.19...2.2.20
[2.2.19]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.18...2.2.19
[2.2.18]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.17...2.2.18
[2.2.17]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.16...2.2.17
[2.2.16]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.15...2.2.16
[2.2.15]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.14...2.2.15
[2.2.14]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.13...2.2.14
[2.2.13]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.12...2.2.13
[2.2.12]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.11...2.2.12
[2.2.11]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.10...2.2.11
[2.2.10]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.9...2.2.10
[2.2.9]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.8...2.2.9
[2.2.8]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.7...2.2.8
[2.2.7]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.6...2.2.7
[2.2.6]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.5...2.2.6
[2.2.5]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.4...2.2.5
[2.2.4]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.3...2.2.4
[2.2.3]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.2...2.2.3
[2.2.2]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.1...2.2.2
[2.2.1]: https://github.com/PolicyEngine/policyengine-api/compare/2.2.0...2.2.1
[2.2.0]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.6...2.2.0
[2.1.6]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.5...2.1.6
[2.1.5]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.4...2.1.5
[2.1.4]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.3...2.1.4
[2.1.3]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.2...2.1.3
[2.1.2]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.1...2.1.2
[2.1.1]: https://github.com/PolicyEngine/policyengine-api/compare/2.1.0...2.1.1
[2.1.0]: https://github.com/PolicyEngine/policyengine-api/compare/2.0.5...2.1.0
[2.0.5]: https://github.com/PolicyEngine/policyengine-api/compare/2.0.4...2.0.5
[2.0.4]: https://github.com/PolicyEngine/policyengine-api/compare/2.0.3...2.0.4
[2.0.3]: https://github.com/PolicyEngine/policyengine-api/compare/2.0.2...2.0.3
[2.0.2]: https://github.com/PolicyEngine/policyengine-api/compare/2.0.1...2.0.2
[2.0.1]: https://github.com/PolicyEngine/policyengine-api/compare/2.0.0...2.0.1
[2.0.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.34.2...2.0.0
[1.34.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.34.1...1.34.2
[1.34.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.34.0...1.34.1
[1.34.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.33.3...1.34.0
[1.33.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.33.2...1.33.3
[1.33.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.33.1...1.33.2
[1.33.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.33.0...1.33.1
[1.33.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.32.0...1.33.0
[1.32.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.31.1...1.32.0
[1.31.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.31.0...1.31.1
[1.31.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.30.1...1.31.0
[1.30.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.30.0...1.30.1
[1.30.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.29.1...1.30.0
[1.29.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.29.0...1.29.1
[1.29.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.6...1.29.0
[1.28.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.5...1.28.6
[1.28.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.4...1.28.5
[1.28.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.3...1.28.4
[1.28.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.2...1.28.3
[1.28.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.1...1.28.2
[1.28.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.28.0...1.28.1
[1.28.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.15...1.28.0
[1.27.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.14...1.27.15
[1.27.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.13...1.27.14
[1.27.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.12...1.27.13
[1.27.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.11...1.27.12
[1.27.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.10...1.27.11
[1.27.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.9...1.27.10
[1.27.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.8...1.27.9
[1.27.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.7...1.27.8
[1.27.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.6...1.27.7
[1.27.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.5...1.27.6
[1.27.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.4...1.27.5
[1.27.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.3...1.27.4
[1.27.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.2...1.27.3
[1.27.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.1...1.27.2
[1.27.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.27.0...1.27.1
[1.27.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.45...1.27.0
[1.26.45]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.44...1.26.45
[1.26.44]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.43...1.26.44
[1.26.43]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.42...1.26.43
[1.26.42]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.41...1.26.42
[1.26.41]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.40...1.26.41
[1.26.40]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.39...1.26.40
[1.26.39]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.38...1.26.39
[1.26.38]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.37...1.26.38
[1.26.37]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.36...1.26.37
[1.26.36]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.35...1.26.36
[1.26.35]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.34...1.26.35
[1.26.34]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.33...1.26.34
[1.26.33]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.32...1.26.33
[1.26.32]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.31...1.26.32
[1.26.31]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.30...1.26.31
[1.26.30]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.29...1.26.30
[1.26.29]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.28...1.26.29
[1.26.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.27...1.26.28
[1.26.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.26...1.26.27
[1.26.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.25...1.26.26
[1.26.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.24...1.26.25
[1.26.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.23...1.26.24
[1.26.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.22...1.26.23
[1.26.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.21...1.26.22
[1.26.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.20...1.26.21
[1.26.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.19...1.26.20
[1.26.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.18...1.26.19
[1.26.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.17...1.26.18
[1.26.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.16...1.26.17
[1.26.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.15...1.26.16
[1.26.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.14...1.26.15
[1.26.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.13...1.26.14
[1.26.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.12...1.26.13
[1.26.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.11...1.26.12
[1.26.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.10...1.26.11
[1.26.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.9...1.26.10
[1.26.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.8...1.26.9
[1.26.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.7...1.26.8
[1.26.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.6...1.26.7
[1.26.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.5...1.26.6
[1.26.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.4...1.26.5
[1.26.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.3...1.26.4
[1.26.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.2...1.26.3
[1.26.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.1...1.26.2
[1.26.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.26.0...1.26.1
[1.26.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.7...1.26.0
[1.25.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.6...1.25.7
[1.25.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.5...1.25.6
[1.25.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.4...1.25.5
[1.25.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.3...1.25.4
[1.25.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.2...1.25.3
[1.25.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.1...1.25.2
[1.25.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.25.0...1.25.1
[1.25.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.9...1.25.0
[1.24.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.8...1.24.9
[1.24.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.7...1.24.8
[1.24.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.6...1.24.7
[1.24.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.5...1.24.6
[1.24.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.4...1.24.5
[1.24.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.3...1.24.4
[1.24.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.2...1.24.3
[1.24.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.1...1.24.2
[1.24.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.24.0...1.24.1
[1.24.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.23.5...1.24.0
[1.23.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.23.4...1.23.5
[1.23.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.23.3...1.23.4
[1.23.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.23.2...1.23.3
[1.23.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.23.1...1.23.2
[1.23.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.23.0...1.23.1
[1.23.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.22.2...1.23.0
[1.22.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.22.1...1.22.2
[1.22.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.22.0...1.22.1
[1.22.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.21.0...1.22.0
[1.21.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.8...1.21.0
[1.20.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.7...1.20.8
[1.20.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.6...1.20.7
[1.20.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.5...1.20.6
[1.20.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.4...1.20.5
[1.20.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.3...1.20.4
[1.20.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.2...1.20.3
[1.20.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.1...1.20.2
[1.20.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.20.0...1.20.1
[1.20.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.26...1.20.0
[1.19.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.25...1.19.26
[1.19.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.24...1.19.25
[1.19.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.23...1.19.24
[1.19.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.22...1.19.23
[1.19.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.21...1.19.22
[1.19.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.20...1.19.21
[1.19.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.19...1.19.20
[1.19.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.18...1.19.19
[1.19.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.17...1.19.18
[1.19.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.16...1.19.17
[1.19.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.15...1.19.16
[1.19.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.14...1.19.15
[1.19.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.13...1.19.14
[1.19.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.12...1.19.13
[1.19.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.11...1.19.12
[1.19.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.10...1.19.11
[1.19.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.9...1.19.10
[1.19.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.8...1.19.9
[1.19.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.7...1.19.8
[1.19.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.6...1.19.7
[1.19.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.5...1.19.6
[1.19.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.4...1.19.5
[1.19.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.3...1.19.4
[1.19.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.2...1.19.3
[1.19.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.1...1.19.2
[1.19.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.19.0...1.19.1
[1.19.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.18.4...1.19.0
[1.18.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.18.3...1.18.4
[1.18.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.18.2...1.18.3
[1.18.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.18.1...1.18.2
[1.18.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.18.0...1.18.1
[1.18.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.22...1.18.0
[1.17.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.21...1.17.22
[1.17.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.20...1.17.21
[1.17.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.19...1.17.20
[1.17.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.18...1.17.19
[1.17.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.17...1.17.18
[1.17.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.16...1.17.17
[1.17.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.15...1.17.16
[1.17.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.14...1.17.15
[1.17.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.13...1.17.14
[1.17.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.12...1.17.13
[1.17.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.11...1.17.12
[1.17.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.10...1.17.11
[1.17.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.9...1.17.10
[1.17.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.8...1.17.9
[1.17.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.7...1.17.8
[1.17.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.6...1.17.7
[1.17.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.5...1.17.6
[1.17.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.4...1.17.5
[1.17.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.3...1.17.4
[1.17.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.2...1.17.3
[1.17.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.1...1.17.2
[1.17.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.17.0...1.17.1
[1.17.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.16.3...1.17.0
[1.16.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.16.2...1.16.3
[1.16.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.16.1...1.16.2
[1.16.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.16.0...1.16.1
[1.16.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.42...1.16.0
[1.15.42]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.41...1.15.42
[1.15.41]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.40...1.15.41
[1.15.40]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.39...1.15.40
[1.15.39]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.38...1.15.39
[1.15.38]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.37...1.15.38
[1.15.37]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.36...1.15.37
[1.15.36]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.35...1.15.36
[1.15.35]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.34...1.15.35
[1.15.34]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.33...1.15.34
[1.15.33]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.32...1.15.33
[1.15.32]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.31...1.15.32
[1.15.31]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.30...1.15.31
[1.15.30]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.29...1.15.30
[1.15.29]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.28...1.15.29
[1.15.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.27...1.15.28
[1.15.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.26...1.15.27
[1.15.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.25...1.15.26
[1.15.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.24...1.15.25
[1.15.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.23...1.15.24
[1.15.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.22...1.15.23
[1.15.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.21...1.15.22
[1.15.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.20...1.15.21
[1.15.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.19...1.15.20
[1.15.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.18...1.15.19
[1.15.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.17...1.15.18
[1.15.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.16...1.15.17
[1.15.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.15...1.15.16
[1.15.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.14...1.15.15
[1.15.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.13...1.15.14
[1.15.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.12...1.15.13
[1.15.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.11...1.15.12
[1.15.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.10...1.15.11
[1.15.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.9...1.15.10
[1.15.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.8...1.15.9
[1.15.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.7...1.15.8
[1.15.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.6...1.15.7
[1.15.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.5...1.15.6
[1.15.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.4...1.15.5
[1.15.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.3...1.15.4
[1.15.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.2...1.15.3
[1.15.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.1...1.15.2
[1.15.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.15.0...1.15.1
[1.15.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.28...1.15.0
[1.14.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.27...1.14.28
[1.14.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.26...1.14.27
[1.14.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.25...1.14.26
[1.14.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.24...1.14.25
[1.14.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.23...1.14.24
[1.14.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.22...1.14.23
[1.14.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.21...1.14.22
[1.14.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.20...1.14.21
[1.14.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.19...1.14.20
[1.14.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.18...1.14.19
[1.14.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.17...1.14.18
[1.14.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.16...1.14.17
[1.14.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.15...1.14.16
[1.14.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.14...1.14.15
[1.14.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.13...1.14.14
[1.14.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.12...1.14.13
[1.14.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.11...1.14.12
[1.14.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.10...1.14.11
[1.14.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.9...1.14.10
[1.14.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.8...1.14.9
[1.14.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.7...1.14.8
[1.14.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.6...1.14.7
[1.14.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.5...1.14.6
[1.14.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.4...1.14.5
[1.14.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.3...1.14.4
[1.14.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.2...1.14.3
[1.14.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.1...1.14.2
[1.14.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.14.0...1.14.1
[1.14.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.13.4...1.14.0
[1.13.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.13.3...1.13.4
[1.13.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.13.2...1.13.3
[1.13.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.13.1...1.13.2
[1.13.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.13.0...1.13.1
[1.13.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.27...1.13.0
[1.12.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.26...1.12.27
[1.12.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.25...1.12.26
[1.12.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.24...1.12.25
[1.12.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.23...1.12.24
[1.12.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.22...1.12.23
[1.12.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.21...1.12.22
[1.12.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.20...1.12.21
[1.12.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.19...1.12.20
[1.12.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.18...1.12.19
[1.12.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.17...1.12.18
[1.12.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.16...1.12.17
[1.12.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.15...1.12.16
[1.12.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.14...1.12.15
[1.12.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.13...1.12.14
[1.12.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.12...1.12.13
[1.12.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.11...1.12.12
[1.12.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.10...1.12.11
[1.12.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.9...1.12.10
[1.12.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.8...1.12.9
[1.12.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.7...1.12.8
[1.12.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.6...1.12.7
[1.12.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.5...1.12.6
[1.12.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.4...1.12.5
[1.12.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.3...1.12.4
[1.12.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.2...1.12.3
[1.12.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.1...1.12.2
[1.12.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.12.0...1.12.1
[1.12.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.36...1.12.0
[1.11.36]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.35...1.11.36
[1.11.35]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.34...1.11.35
[1.11.34]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.33...1.11.34
[1.11.33]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.32...1.11.33
[1.11.32]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.31...1.11.32
[1.11.31]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.30...1.11.31
[1.11.30]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.29...1.11.30
[1.11.29]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.28...1.11.29
[1.11.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.27...1.11.28
[1.11.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.26...1.11.27
[1.11.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.25...1.11.26
[1.11.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.24...1.11.25
[1.11.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.23...1.11.24
[1.11.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.22...1.11.23
[1.11.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.21...1.11.22
[1.11.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.20...1.11.21
[1.11.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.19...1.11.20
[1.11.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.18...1.11.19
[1.11.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.17...1.11.18
[1.11.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.16...1.11.17
[1.11.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.15...1.11.16
[1.11.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.14...1.11.15
[1.11.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.13...1.11.14
[1.11.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.12...1.11.13
[1.11.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.11...1.11.12
[1.11.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.10...1.11.11
[1.11.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.9...1.11.10
[1.11.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.8...1.11.9
[1.11.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.7...1.11.8
[1.11.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.6...1.11.7
[1.11.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.5...1.11.6
[1.11.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.4...1.11.5
[1.11.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.3...1.11.4
[1.11.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.2...1.11.3
[1.11.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.1...1.11.2
[1.11.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.11.0...1.11.1
[1.11.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.99...1.11.0
[1.10.99]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.98...1.10.99
[1.10.98]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.98...1.10.98
[1.10.98]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.97...1.10.98
[1.10.97]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.96...1.10.97
[1.10.96]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.95...1.10.96
[1.10.95]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.94...1.10.95
[1.10.94]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.93...1.10.94
[1.10.93]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.92...1.10.93
[1.10.92]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.91...1.10.92
[1.10.91]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.90...1.10.91
[1.10.90]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.89...1.10.90
[1.10.89]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.88...1.10.89
[1.10.88]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.87...1.10.88
[1.10.87]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.86...1.10.87
[1.10.86]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.85...1.10.86
[1.10.85]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.84...1.10.85
[1.10.84]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.83...1.10.84
[1.10.83]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.82...1.10.83
[1.10.82]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.81...1.10.82
[1.10.81]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.80...1.10.81
[1.10.80]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.79...1.10.80
[1.10.79]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.78...1.10.79
[1.10.78]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.77...1.10.78
[1.10.77]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.76...1.10.77
[1.10.76]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.75...1.10.76
[1.10.75]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.74...1.10.75
[1.10.74]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.73...1.10.74
[1.10.73]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.72...1.10.73
[1.10.72]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.71...1.10.72
[1.10.71]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.70...1.10.71
[1.10.70]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.69...1.10.70
[1.10.69]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.68...1.10.69
[1.10.68]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.67...1.10.68
[1.10.67]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.66...1.10.67
[1.10.66]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.65...1.10.66
[1.10.65]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.64...1.10.65
[1.10.64]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.63...1.10.64
[1.10.63]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.62...1.10.63
[1.10.62]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.61...1.10.62
[1.10.61]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.60...1.10.61
[1.10.60]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.59...1.10.60
[1.10.59]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.58...1.10.59
[1.10.58]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.57...1.10.58
[1.10.57]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.56...1.10.57
[1.10.56]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.55...1.10.56
[1.10.55]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.54...1.10.55
[1.10.54]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.53...1.10.54
[1.10.53]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.52...1.10.53
[1.10.52]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.51...1.10.52
[1.10.51]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.50...1.10.51
[1.10.50]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.49...1.10.50
[1.10.49]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.48...1.10.49
[1.10.48]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.47...1.10.48
[1.10.47]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.46...1.10.47
[1.10.46]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.45...1.10.46
[1.10.45]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.44...1.10.45
[1.10.44]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.43...1.10.44
[1.10.43]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.42...1.10.43
[1.10.42]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.41...1.10.42
[1.10.41]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.40...1.10.41
[1.10.40]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.39...1.10.40
[1.10.39]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.38...1.10.39
[1.10.38]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.37...1.10.38
[1.10.37]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.36...1.10.37
[1.10.36]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.35...1.10.36
[1.10.35]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.34...1.10.35
[1.10.34]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.33...1.10.34
[1.10.33]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.32...1.10.33
[1.10.32]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.31...1.10.32
[1.10.31]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.30...1.10.31
[1.10.30]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.29...1.10.30
[1.10.29]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.28...1.10.29
[1.10.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.27...1.10.28
[1.10.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.26...1.10.27
[1.10.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.25...1.10.26
[1.10.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.24...1.10.25
[1.10.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.23...1.10.24
[1.10.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.22...1.10.23
[1.10.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.21...1.10.22
[1.10.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.20...1.10.21
[1.10.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.19...1.10.20
[1.10.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.18...1.10.19
[1.10.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.17...1.10.18
[1.10.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.16...1.10.17
[1.10.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.15...1.10.16
[1.10.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.14...1.10.15
[1.10.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.13...1.10.14
[1.10.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.12...1.10.13
[1.10.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.11...1.10.12
[1.10.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.10...1.10.11
[1.10.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.9...1.10.10
[1.10.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.8...1.10.9
[1.10.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.7...1.10.8
[1.10.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.6...1.10.7
[1.10.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.5...1.10.6
[1.10.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.4...1.10.5
[1.10.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.3...1.10.4
[1.10.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.2...1.10.3
[1.10.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.1...1.10.2
[1.10.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.10.0...1.10.1
[1.10.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.30...1.10.0
[1.9.30]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.29...1.9.30
[1.9.29]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.28...1.9.29
[1.9.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.27...1.9.28
[1.9.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.26...1.9.27
[1.9.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.25...1.9.26
[1.9.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.24...1.9.25
[1.9.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.23...1.9.24
[1.9.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.22...1.9.23
[1.9.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.21...1.9.22
[1.9.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.20...1.9.21
[1.9.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.19...1.9.20
[1.9.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.18...1.9.19
[1.9.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.17...1.9.18
[1.9.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.16...1.9.17
[1.9.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.15...1.9.16
[1.9.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.14...1.9.15
[1.9.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.13...1.9.14
[1.9.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.12...1.9.13
[1.9.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.11...1.9.12
[1.9.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.10...1.9.11
[1.9.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.9...1.9.10
[1.9.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.8...1.9.9
[1.9.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.7...1.9.8
[1.9.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.6...1.9.7
[1.9.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.5...1.9.6
[1.9.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.4...1.9.5
[1.9.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.3...1.9.4
[1.9.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.2...1.9.3
[1.9.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.1...1.9.2
[1.9.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.9.0...1.9.1
[1.9.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.8.0...1.9.0
[1.8.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.7.1...1.8.0
[1.7.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.7.0...1.7.1
[1.7.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.43...1.7.0
[1.6.43]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.42...1.6.43
[1.6.42]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.41...1.6.42
[1.6.41]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.40...1.6.41
[1.6.40]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.39...1.6.40
[1.6.39]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.38...1.6.39
[1.6.38]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.37...1.6.38
[1.6.37]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.36...1.6.37
[1.6.36]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.35...1.6.36
[1.6.35]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.34...1.6.35
[1.6.34]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.33...1.6.34
[1.6.33]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.32...1.6.33
[1.6.32]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.31...1.6.32
[1.6.31]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.30...1.6.31
[1.6.30]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.29...1.6.30
[1.6.29]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.28...1.6.29
[1.6.28]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.27...1.6.28
[1.6.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.26...1.6.27
[1.6.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.25...1.6.26
[1.6.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.24...1.6.25
[1.6.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.23...1.6.24
[1.6.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.22...1.6.23
[1.6.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.21...1.6.22
[1.6.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.20...1.6.21
[1.6.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.19...1.6.20
[1.6.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.18...1.6.19
[1.6.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.17...1.6.18
[1.6.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.16...1.6.17
[1.6.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.15...1.6.16
[1.6.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.14...1.6.15
[1.6.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.13...1.6.14
[1.6.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.12...1.6.13
[1.6.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.11...1.6.12
[1.6.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.10...1.6.11
[1.6.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.9...1.6.10
[1.6.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.8...1.6.9
[1.6.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.7...1.6.8
[1.6.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.6...1.6.7
[1.6.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.5...1.6.6
[1.6.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.4...1.6.5
[1.6.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.3...1.6.4
[1.6.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.2...1.6.3
[1.6.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.1...1.6.2
[1.6.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.6.0...1.6.1
[1.6.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.27...1.6.0
[1.5.27]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.26...1.5.27
[1.5.26]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.25...1.5.26
[1.5.25]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.24...1.5.25
[1.5.24]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.23...1.5.24
[1.5.23]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.22...1.5.23
[1.5.22]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.21...1.5.22
[1.5.21]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.20...1.5.21
[1.5.20]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.19...1.5.20
[1.5.19]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.18...1.5.19
[1.5.18]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.17...1.5.18
[1.5.17]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.16...1.5.17
[1.5.16]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.15...1.5.16
[1.5.15]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.14...1.5.15
[1.5.14]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.13...1.5.14
[1.5.13]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.12...1.5.13
[1.5.12]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.11...1.5.12
[1.5.11]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.10...1.5.11
[1.5.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.9...1.5.10
[1.5.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.8...1.5.9
[1.5.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.7...1.5.8
[1.5.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.6...1.5.7
[1.5.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.5...1.5.6
[1.5.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.4...1.5.5
[1.5.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.3...1.5.4
[1.5.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.2...1.5.3
[1.5.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.1...1.5.2
[1.5.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.5.0...1.5.1
[1.5.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.8...1.5.0
[1.4.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.7...1.4.8
[1.4.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.6...1.4.7
[1.4.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.5...1.4.6
[1.4.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.4...1.4.5
[1.4.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.3...1.4.4
[1.4.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.2...1.4.3
[1.4.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.1...1.4.2
[1.4.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.4.0...1.4.1
[1.4.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.10...1.4.0
[1.3.10]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.9...1.3.10
[1.3.9]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.8...1.3.9
[1.3.8]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.7...1.3.8
[1.3.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.6...1.3.7
[1.3.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.5...1.3.6
[1.3.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.4...1.3.5
[1.3.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.3...1.3.4
[1.3.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.2...1.3.3
[1.3.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.1...1.3.2
[1.3.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.3.0...1.3.1
[1.3.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.2.5...1.3.0
[1.2.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.2.4...1.2.5
[1.2.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.2.3...1.2.4
[1.2.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.2.2...1.2.3
[1.2.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.2.1...1.2.2
[1.2.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.2.0...1.2.1
[1.2.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.7...1.2.0
[1.1.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.6...1.1.7
[1.1.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.5...1.1.6
[1.1.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.4...1.1.5
[1.1.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.3...1.1.4
[1.1.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.2...1.1.3
[1.1.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.1...1.1.2
[1.1.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.1.0...1.1.1
[1.1.0]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.7...1.1.0
[1.0.7]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.6...1.0.7
[1.0.6]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.5...1.0.6
[1.0.5]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.4...1.0.5
[1.0.4]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.3...1.0.4
[1.0.3]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.2...1.0.3
[1.0.2]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.1...1.0.2
[1.0.1]: https://github.com/PolicyEngine/policyengine-api/compare/1.0.0...1.0.1
[1.0.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.25...1.0.0
[0.13.25]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.24...0.13.25
[0.13.24]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.23...0.13.24
[0.13.23]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.22...0.13.23
[0.13.22]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.21...0.13.22
[0.13.21]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.20...0.13.21
[0.13.20]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.19...0.13.20
[0.13.19]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.18...0.13.19
[0.13.18]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.17...0.13.18
[0.13.17]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.16...0.13.17
[0.13.16]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.15...0.13.16
[0.13.15]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.14...0.13.15
[0.13.14]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.13...0.13.14
[0.13.13]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.12...0.13.13
[0.13.12]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.11...0.13.12
[0.13.11]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.10...0.13.11
[0.13.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.9...0.13.10
[0.13.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.8...0.13.9
[0.13.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.7...0.13.8
[0.13.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.6...0.13.7
[0.13.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.5...0.13.6
[0.13.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.4...0.13.5
[0.13.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.3...0.13.4
[0.13.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.2...0.13.3
[0.13.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.1...0.13.2
[0.13.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.13.0...0.13.1
[0.13.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.12.4...0.13.0
[0.12.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.12.3...0.12.4
[0.12.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.12.2...0.12.3
[0.12.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.12.1...0.12.2
[0.12.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.12.0...0.12.1
[0.12.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.18...0.12.0
[0.11.18]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.17...0.11.18
[0.11.17]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.16...0.11.17
[0.11.16]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.15...0.11.16
[0.11.15]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.14...0.11.15
[0.11.14]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.13...0.11.14
[0.11.13]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.12...0.11.13
[0.11.12]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.11...0.11.12
[0.11.11]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.10...0.11.11
[0.11.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.9...0.11.10
[0.11.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.8...0.11.9
[0.11.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.7...0.11.8
[0.11.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.6...0.11.7
[0.11.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.5...0.11.6
[0.11.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.4...0.11.5
[0.11.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.3...0.11.4
[0.11.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.2...0.11.3
[0.11.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.1...0.11.2
[0.11.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.11.0...0.11.1
[0.11.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.10.3...0.11.0
[0.10.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.10.2...0.10.3
[0.10.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.10.1...0.10.2
[0.10.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.10.0...0.10.1
[0.10.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.22...0.10.0
[0.9.22]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.21...0.9.22
[0.9.21]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.20...0.9.21
[0.9.20]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.19...0.9.20
[0.9.19]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.18...0.9.19
[0.9.18]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.17...0.9.18
[0.9.17]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.16...0.9.17
[0.9.16]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.15...0.9.16
[0.9.15]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.14...0.9.15
[0.9.14]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.13...0.9.14
[0.9.13]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.12...0.9.13
[0.9.12]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.11...0.9.12
[0.9.11]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.10...0.9.11
[0.9.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.9...0.9.10
[0.9.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.8...0.9.9
[0.9.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.7...0.9.8
[0.9.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.6...0.9.7
[0.9.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.5...0.9.6
[0.9.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.4...0.9.5
[0.9.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.3...0.9.4
[0.9.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.2...0.9.3
[0.9.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.1...0.9.2
[0.9.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.9.0...0.9.1
[0.9.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.19...0.9.0
[0.8.19]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.18...0.8.19
[0.8.18]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.17...0.8.18
[0.8.17]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.16...0.8.17
[0.8.16]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.15...0.8.16
[0.8.15]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.14...0.8.15
[0.8.14]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.13...0.8.14
[0.8.13]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.12...0.8.13
[0.8.12]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.11...0.8.12
[0.8.11]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.10...0.8.11
[0.8.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.9...0.8.10
[0.8.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.8...0.8.9
[0.8.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.7...0.8.8
[0.8.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.6...0.8.7
[0.8.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.5...0.8.6
[0.8.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.4...0.8.5
[0.8.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.3...0.8.4
[0.8.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.2...0.8.3
[0.8.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.1...0.8.2
[0.8.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.8.0...0.8.1
[0.8.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.30...0.8.0
[0.7.30]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.29...0.7.30
[0.7.29]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.28...0.7.29
[0.7.28]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.27...0.7.28
[0.7.27]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.26...0.7.27
[0.7.26]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.25...0.7.26
[0.7.25]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.24...0.7.25
[0.7.24]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.23...0.7.24
[0.7.23]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.22...0.7.23
[0.7.22]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.21...0.7.22
[0.7.21]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.20...0.7.21
[0.7.20]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.19...0.7.20
[0.7.19]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.18...0.7.19
[0.7.18]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.17...0.7.18
[0.7.17]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.16...0.7.17
[0.7.16]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.15...0.7.16
[0.7.15]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.14...0.7.15
[0.7.14]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.13...0.7.14
[0.7.13]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.12...0.7.13
[0.7.12]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.11...0.7.12
[0.7.11]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.10...0.7.11
[0.7.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.9...0.7.10
[0.7.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.8...0.7.9
[0.7.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.7...0.7.8
[0.7.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.6...0.7.7
[0.7.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.5...0.7.6
[0.7.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.4...0.7.5
[0.7.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.3...0.7.4
[0.7.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.2...0.7.3
[0.7.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.1...0.7.2
[0.7.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.7.0...0.7.1
[0.7.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.10...0.7.0
[0.6.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.9...0.6.10
[0.6.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.8...0.6.9
[0.6.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.7...0.6.8
[0.6.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.6...0.6.7
[0.6.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.5...0.6.6
[0.6.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.4...0.6.5
[0.6.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.3...0.6.4
[0.6.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.2...0.6.3
[0.6.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.1...0.6.2
[0.6.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.6.0...0.6.1
[0.6.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.7...0.6.0
[0.5.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.6...0.5.7
[0.5.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.5...0.5.6
[0.5.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.4...0.5.5
[0.5.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.3...0.5.4
[0.5.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.2...0.5.3
[0.5.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.1...0.5.2
[0.5.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.5.0...0.5.1
[0.5.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.4.2...0.5.0
[0.4.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.4.1...0.4.2
[0.4.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.4.0...0.4.1
[0.4.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.6...0.4.0
[0.3.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.5...0.3.6
[0.3.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.4...0.3.5
[0.3.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.3...0.3.4
[0.3.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.2...0.3.3
[0.3.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.1...0.3.2
[0.3.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.3.0...0.3.1
[0.3.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.2.5...0.3.0
[0.2.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.2.4...0.2.5
[0.2.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.2.3...0.2.4
[0.2.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.2.2...0.2.3
[0.2.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.2.1...0.2.2
[0.2.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.2.0...0.2.1
[0.2.0]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.12...0.2.0
[0.1.12]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.11...0.1.12
[0.1.11]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.10...0.1.11
[0.1.10]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.9...0.1.10
[0.1.9]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.8...0.1.9
[0.1.8]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.7...0.1.8
[0.1.7]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.6...0.1.7
[0.1.6]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.5...0.1.6
[0.1.5]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.4...0.1.5
[0.1.4]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.3...0.1.4
[0.1.3]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.2...0.1.3
[0.1.2]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.1...0.1.2
[0.1.1]: https://github.com/PolicyEngine/policyengine-api/compare/0.1.0...0.1.1
