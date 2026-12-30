# Rewriting stored policies

`scripts/rewrite_stored_policies.py` changes policies that API v1 and API v2
have already stored. This page has the steps to run it: the preconditions, the
dry run, the run, the checks and the undo. Run all of them in staging first,
then in production. Each `--apply` or `--restore` against staging's or
production's databases needs its own go-ahead from the person responsible for
them.

It has one command, `paths`, which gives stored UK policies the current names
of their parameters. Until the create routes began to do so themselves, a
policy was stored under the name it was sent with, so older policies still
name:

- ten National Insurance rates and thresholds by the paths they had before
  policyengine-uk moved them into scale brackets
  (`UK_OLD_NATIONAL_INSURANCE_PATHS` in
  `policyengine_api/dynamic_parameters.py`);
- the labour-supply responses under `gov.simulation.labor_supply_responses.`,
  with the US spelling.

Both names give the same results on the versions that read them. A later .py
version's catalog has only the current ones.

## What it changes

| Database | Rows | Change |
|---|---|---|
| API v1 (Cloud SQL) | `policy` | The content's names and `policy_hash`. The ID, label and `api_version` stay. |
| API v2 (Supabase) | `legacy_policy_mappings` | `source_policy_hash`, for every rewritten policy that has a copy. `policy_id` and `dynamic_id` too, where the copy named an old path. |
| API v2 | `policies`, `dynamics` and their values | New rows only: a new copy of each API v1 policy whose copy named an old path, unless a policy with that content is stored already. No stored one is edited or deleted. |
| API v2 | `user_policies` | `policy_id`, for the saved policies that belong to an API v1 policy with a new copy. |
| API v2 | `user_report_associations` | `report_id`, for the saved reports whose report has no run and uses an old copy. Its ID, owner, name, settings and times stay. |
| API v2 | `reports`, `simulations` | New rows only, stored by the simulation service: the report each of those saved reports moves to, with its two simulations, unless the service has one with that definition already. |

Reports, simulations and household jobs keep the policy they have, because its
ID is part of what identifies them. A report made from an old copy still opens
with its stored results. Once API v1 runs a .py version whose catalog lacks the
old path, that report can't be run again, so read the dry run's list of them
before the run.

A report that has never been calculated has no results to keep. A saved report
(a row of `user_report_associations`) that names one, and whose report uses an
old copy, moves to the report with the old copy's new copy in its place, with
the same kind, year, region, budget window, household and dynamics. The
command asks the simulation service for that report through
`POST /reports/without-run`, which finds or creates it and starts no run: app
v3 starts its first run when someone opens it. Each report is asked for once,
however many saved reports name it. The old report stays. A moved saved
report's household links (`user_report_user_households`) keep their household
reports: each has a run, so it keeps its policy, as every calculated report
does.

An old copy's new copy is a UK policy that sets the old copy's values under
their current names: usually the copy that the run makes, or an earlier run
made, for an API v1 policy with those values, the old copy's own or another,
so a later run moves the saved reports that an earlier one couldn't. One on the installed .py version's catalog comes first; after API v1
moves to a later .py version, the earlier run's copy on its own catalog
version is used. The simulation service reads a policy's values by their
names, so it calculates the same.

It leaves these rows, and lists each with its reason:

| Reason | What it is |
|---|---|
| `conflicting_values` | An API v1 policy that sets one parameter under both its names, with values that can't be merged: they differ for the same dates, or one has no end date and shares dates with another period. Under one name, the later of those two would end the earlier, and the results would change. |
| `api_v1_policy_left` | An API v2 policy whose API v1 policy was left, or a saved policy that names one. |
| `no_api_v1_policy` | An API v2 policy that names an old path and has no API v1 policy behind it, or a saved policy that names one. In a second run, also the old copies that the first one replaced. |
| `not_of_the_copys_api_v1_policy` | A saved policy that names an old copy and doesn't belong to that copy's API v1 policy. |
| `copy_failed` | An API v1 policy that can't be copied again, such as one that sets a parameter the running catalog lacks (`errors` has the reason), or a saved policy that would have moved with it. |
| `failed` | An API v1 policy or a saved policy whose row couldn't be written (`error` has the class of the error). The others are. |

A saved report whose report uses an old copy and has a run that didn't fail
keeps its report, and isn't listed. It leaves and lists, under
`user_report_associations.left`, a saved report whose report:

| Reason | What it is |
|---|---|
| `every_run_failed` | Has runs, which all failed. It keeps its report: its owner can run it again while API v1's .py version reads the old names. It doesn't fail the closing check. |
| `definition_not_rebuilt` | Can't be asked for again as it is: `detail` says why. The service gives a new report the installed catalog's region of the same code, and that region's own dataset. `spm_selection`: it has an SPM selection, which the command doesn't send; `dataset_not_the_regions_own`: its dataset's name isn't that of the installed catalog region's own; `region_missing`: it has no region, or the installed catalog has none of its code; `simulation_missing`: it lacks a simulation; `no_side_uses_the_old_copy`: it names the old copy only as its own policy, and neither simulation uses it. |
| `no_new_copy` | Uses an old copy whose values no policy sets under current names, so no run replaces it: for example, it has no API v1 policy and no other policy has its values, or its API v1 policy's values are others. It comes before every other reason but `every_run_failed`, and doesn't fail the closing check. `several_new_copies`: more than one policy on one catalog version sets its values (`detail` lists them). |
| `failed` | Wasn't moved: the simulation service refused the report or didn't answer, or the row couldn't be written. `detail` has the class of the error and, from the simulation service, the message and the service's code; a database error's message, which holds its statement and values, isn't printed. The next run tries again. |
| `changed_since` | Was calculated, changed to another report or deleted after the run read it. |

## Preconditions

1. The deployed API v1 has the create routes that store current names. If it
   doesn't, a policy stored after the run can name an old path again.
2. The checkout is of the commit deployed in that environment, with its locked
   dependencies (`uv sync --frozen --extra dev`). New copies are bound to the
   catalog of the .py version that is installed, which must be the version
   that API v1 runs there.
3. Nothing else that writes `legacy_policy_mappings`, `user_policies` or
   `user_report_associations` in bulk, such as
   `scripts/migrate_saved_records_to_api_v2.py`, is running or may still have
   to go back to an earlier snapshot of them.
4. Both databases have a backup from that day:
   - API v1: Cloud SQL's newest automatic backup, or one made with
     `gcloud sql backups create` by a person with the Cloud SQL Editor role;
   - API v2: `pg_dump --table` of `policies`, `dynamics`, `parameter_values`,
     `dynamic_parameter_values`, `legacy_policy_mappings`, `user_policies` and
     `user_report_associations`.
5. When the dry run lists a saved report to move: the simulation service of
   that environment has `POST /reports/without-run`, and calculates on the .py
   version that API v1 is deployed with. Each request names that version, and
   the service refuses one it has no worker for; the saved report is then
   listed as `failed`.
6. The person running it has the access below.

## Access and settings

The command connects as the deployed API v1 does. It takes every value from the
environment. The values are those of the deployed service in that environment;
don't write them into a file in the checkout. The document and the backup file
name the Cloud SQL instance, so don't paste either into an issue or a chat.

| Variable | What it is | Where its value comes from |
|---|---|---|
| `POLICYENGINE_DB_INSTANCE_CONNECTION_NAME` | API v1's Cloud SQL instance | The GitHub environment variable of that name |
| `POLICYENGINE_DB_PASSWORD` | The password of `policyengine`, the service's own user | The Secret Manager secret that `CLOUD_RUN_POLICYENGINE_DB_PASSWORD_SECRET` names for staging, and `PRODUCTION_CLOUD_RUN_POLICYENGINE_DB_PASSWORD_SECRET` for production |
| `POLICYENGINE_DB_USER` | Another user than `policyengine` | Leave it unset |
| `V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE`, or `V2_RUNTIME_DATABASE_URL` | API v2's database, as the runtime role | The deployed service's own setting |
| `V2_SUPABASE_PROJECT_REF`, `V2_SUPABASE_ENVIRONMENT` | The project and environment that the URL must match | The deployed service's own settings |

When the dry run lists a saved report to move, a run also calls the simulation
service, as API v1's simulation client does, and needs these. A run that lacks
them stops before it writes anything; a dry run doesn't read them.

| Variable | What it is | Where its value comes from |
|---|---|---|
| `SIMULATION_ENTRYPOINT_URL` | The simulation service of that environment | The deployed service's own setting. Deploys set it from the GitHub Actions environment secret of that name. |
| `SIM_ENTRYPOINT` | Which service API v1's simulation client calls: `cloud_run_simulation_entrypoint` | The deployed service's own setting. Deploys set it from the GitHub Actions environment variable of that name. |
| `GATEWAY_AUTH_ISSUER`, `GATEWAY_AUTH_AUDIENCE`, `GATEWAY_AUTH_CLIENT_ID` | The Auth0 credentials API v1 calls the service with | The deployed service's own settings. Deploys set them from the GitHub organization secrets of those names. |
| `GATEWAY_AUTH_CLIENT_SECRET_RESOURCE` | The Secret Manager version that holds the client's secret | The deployed service's own setting. Deploys set it from the GitHub organization secret of that name. |
| `GATEWAY_AUTH_REQUIRED` | `1`, so that missing credentials stop the run | The deployed service's own setting, which deploys and its image set to `1` |

The Cloud SQL connector and Secret Manager use the person's Application Default
Credentials. The person needs the Cloud SQL Client role
(`roles/cloudsql.client`) in the project, and read access to the secrets that
hold the password, the gateway client's secret and, when it is named by its
resource, the URL.

Make a folder for the files of each environment's run, outside the checkout,
that only its owner can open:

```bash
RUN_FOLDER=~/stored-policy-paths-staging
```

```bash
mkdir -m 700 "$RUN_FOLDER"
```

Each command below writes to new files there. When you run one again, change
the names in it first, for example to `dry-run-2.json`: the shell empties a
file that `>` names before the command starts, and the earlier lists are lost.

## Dry run

```bash
uv run --frozen python scripts/rewrite_stored_policies.py paths --dry-run > "$RUN_FOLDER/dry-run.json"
```

It writes nothing: its transactions on API v2's database are read only. It
prints one JSON document on standard output; logs go to standard error. Read in
it:

- `environment`, `api_v1_instance` and `policyengine_version`: the environment
  of API v2's database, the Cloud SQL instance that holds API v1's, and the
  installed .py version. Check that both databases are of the environment you
  mean to run on: the settings of one API can be staging's while the other's
  are production's, and nothing else would show it;
- `api_v1_policies.rewritten` and `api_v1_policies.left`: the policies that a
  run changes and leaves;
- `api_v2_policies.new_copies`: the API v1 policies that get a new copy, with
  the saved policies that move to it, and `api_v2_policies.left`;
- `user_policies.moved` and `user_policies.left`. A row that is left has the
  API v1 policies of the copy it names (`api_v1_policy_ids`) and those it
  belongs to itself (`own_api_v1_policy_ids`);
- `legacy_policy_mappings`, which should list policies under `new_hash` only:
  - `new_hash`: the API v1 policies whose mapping gets a new hash;
  - `with_another_hash`: a mapping with neither its API v1 policy's hash nor
    its values. A run corrects it only by giving the policy a new copy, so only
    if `api_v2_policies.new_copies` lists the policy too. Otherwise it stays,
    and fails the closing check if its policy is rewritten;
  - `copy_with_other_values`: a policy also in `new_hash` whose copy's values
    aren't the policy's. It fails the closing check, unless it gets a new
    copy;
  - `failed`: in a run, the mappings whose new hash couldn't be written;
- `named_by`: each report, simulation and household job whose API v2 policy
  names an old path. Each report also has how many runs it has
  (`report_runs`, `budget_window_runs`, and `failed_runs` of both) and the
  saved reports that name it (`user_report_ids`);
- `user_report_associations.moved`: the saved reports that a run moves, each
  with its report (`old_report_id`) and, for each old copy its report uses,
  the new copy that replaces it: the policy (`policy_id`) when it is stored
  already, or the API v1 policies that the run gives it to
  (`new_copy_of_api_v1_policy_ids`). A dry run doesn't call the simulation
  service, so it names no new report. `user_report_associations.left` has
  those it leaves, with their reasons;
- `dynamics_naming_an_old_path`: expected to be empty, because the catalog has
  only ever had the current labour-supply names;
- `naming_a_payroll_cap`: the US policies and dynamics that name
  `gov.contrib.ssa.owners_draw.current_law_cap` or
  `gov.simulation.employer_payroll_tax_incidence.current_law_cap`. A run
  doesn't change them. They are listed because a later policyengine-us version
  removes both.

Stop here, and give the counts and the lists to the person who decides on the
run.

## Run

```bash
uv run --frozen python scripts/rewrite_stored_policies.py paths --apply --backup-file "$RUN_FOLDER/backup.jsonl" > "$RUN_FOLDER/run.json"
```

The backup file must not exist yet. The command writes to it, before each
transaction commits, the old content of every row that the transaction changes
and the key of every row it adds. The file holds stored policies and
the IDs of the people who saved them, so only its owner can read it. Keep it
private, and delete it once an undo is no longer wanted.

A run makes the dry run's checks again before it writes anything. It stops
there, with an error and no document, when no catalog is published for the
installed .py version, or when a saved report is to move and the simulation
service's settings are missing.

API v1's policies change 200 to a transaction, and each new copy has a
transaction of its own. API v1 keeps serving meanwhile. For a moment after each
batch, a policy's mapping still has the old hash; a request that copies that
policy to API v2 just then fails as it does for any changed hash, and works
when it is sent again. A policy that someone saves while its copy is being made
moves to the new copy at the end of the run, or in the next run if this one
stops before that.

It sends one statement for each changed row, and an undo two for each row of
API v1, one after the other. The time is therefore mostly the network's: at
50 ms for each statement, 9,000 rewritten policies take about 8 minutes, and
their undo about 15.

Saved reports move last, each in a transaction of its own, after one
`POST /reports/without-run` for each report they name. A saved report whose
report is calculated meanwhile stays (`changed_since`).

If the command stops part way, run it again with new names for both files. It
goes on from what is left, including a mapping whose API v1 policy was
rewritten and whose hash wasn't written. Keep both backup files.

## Checks

1. The exit code is 0 and `closing_check.passed` is `true`. The check fails
   when any of these is so:
   - a report, simulation or household job in API v2, or a report in API v1,
     that is in the reads before and after the run changed its policy
     (`records_by_policy`). Records that API v1 stored or deleted meanwhile are
     counted apart;
   - a changed mapping's hash isn't its API v1 policy's, or its copy doesn't
     set exactly the values of the rewritten policy (`mappings.wrong`);
   - a policy failed or couldn't be copied again, or a saved policy couldn't be
     moved;
   - a row still names an old path and isn't one of those the run left
     (`unexpected` lists its ID). A saved policy listed there was saved in the
     run's last moments: run the command again, with new names for both files,
     and it moves;
   - a saved report names a report that has no run and uses an old copy.
     `saved_reports_without_runs_on_an_old_copy` counts them by their reason
     in `user_report_associations.left`, or `unexpected` for one saved after
     the run read them. Correct what the reason names, or for `failed` and
     `unexpected` run the command again, with new names for both files. A
     `failed` saved report whose `detail` has the simulation service's code
     was refused, and is refused again until what the code names is
     corrected.
2. `closing_check.still_naming_an_old_path` has the counts that the dry run's
   lists predict. `replaced_by_a_new_copy` counts the old copies that stay for
   the reports that use them.
3. Run the dry run again, into another file. It rewrites no policy, makes no
   new copy, and moves no saved policy and no saved report.
4. Open a few UK reports whose API v1 policy changed, and watch API v1's error
   log for an hour.

## Undo

```bash
uv run --frozen python scripts/rewrite_stored_policies.py paths --restore "$RUN_FOLDER/backup.jsonl" > "$RUN_FOLDER/restore.json"
```

It puts every changed row back as it was, in both databases, newest change
first. A moved saved report gets its old report back; the report it moved to
stays, unlisted, as the simulation service stored it. If there were two runs, restore the second one's file first. It refuses
a file from another environment, or from another Cloud SQL instance, before it
changes anything. The exit code is 0 when every changed row has
its old values again, and it can be run again.

It lists each row that it leaves, with one of these reasons:

| Reason | What it means |
|---|---|
| `role_may_not_delete` | A new API v2 copy. Each stays: it names current paths, and the runtime role can't delete policies. It doesn't change the exit code. |
| `changed_since` | A mapping or saved policy that something else has changed since the run. |
| `missing` | A changed row that isn't there any more: a saved policy that its owner has deleted since, or an API v1 policy whose content has changed since, because its hash is part of its key. |
| `failed` | A row the database refused to change. `detail` has the class of the error. A moved saved report that has been calculated since, so that it names a run of the report it moved to, or published, is one: it keeps that report and its results. |

The undo only knows the rows that its run changed. Two more lists have the rows
stored after the run that no longer match what it put back:

- `mappings_with_another_hash`: a policy first copied to API v2 after the run
  keeps the new hash in its mapping. API v1 goes on serving it, but refuses to
  copy it to API v2 again. A mapping that the dry run already had under
  `with_another_hash` is listed too;
- `saved_policies_on_another_copy`: a policy saved after the run names the new
  copy, while its API v1 policy's mapping names the old one again. Both have the
  same values. API v1 can't copy the person's next change of that saved policy
  to API v2.

They don't change the exit code. Running `--apply` later corrects both.

`referred_to` and `references_unknown` can't come from `paths`. A command that
runs as a role that may delete gets them for an added row that something else
uses, or that could be in use.

Undo a run only while API v1 is on a .py version that reads the old names.

## Another command

`scripts/stored_row_rewrites.py` holds the parts that aren't about parameter
names, for any table of either database: the batches (`rewrite_in_batches`),
the backup file (`BackupFile`, `backed_up_transaction`) and the undo
(`restore`). `copy_again` in `scripts/rewrite_stored_policies.py` gives an API
v1 policy of either country a new API v2 copy.
