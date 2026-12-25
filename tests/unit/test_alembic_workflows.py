from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
# The arguments the migration script passes to uv for each database command.
LOCKED_MIGRATION_COMMAND = "run --frozen python scripts/v1_database_migration.py"


STACKED_PR_CONDITION = (
    "${{ !github.event.pull_request.stack || "
    "github.event.pull_request.stack.base.ref == github.event.pull_request.base.ref }}"
)


def _workflow(name: str) -> str:
    return (REPO / ".github" / "workflows" / name).read_text(encoding="utf-8")


def _job_conditions(job_text: str) -> list[str]:
    return [
        line.strip().removeprefix("if:").strip()
        for line in job_text.splitlines()
        if line.strip().startswith("if:")
    ]


def _long_inline_run_blocks() -> list[str]:
    offenders = []
    block_markers = {"|", "|-", "|+", ">", ">-", ">+"}
    for path in sorted((REPO / ".github" / "workflows").glob("*.y*ml")):
        lines = path.read_text(encoding="utf-8").splitlines()
        line_index = 0
        while line_index < len(lines):
            line = lines[line_index]
            stripped = line.lstrip()
            indentation = len(line) - len(stripped)
            if not (
                stripped.startswith("run:")
                and stripped.removeprefix("run:").strip() in block_markers
            ):
                line_index += 1
                continue

            body_start = line_index + 1
            line_index = body_start
            while line_index < len(lines):
                candidate = lines[line_index]
                candidate_indentation = len(candidate) - len(candidate.lstrip())
                if candidate.strip() and candidate_indentation <= indentation:
                    break
                line_index += 1

            substantive_lines = [
                candidate
                for candidate in lines[body_start:line_index]
                if candidate.strip() and not candidate.lstrip().startswith("#")
            ]
            if len(substantive_lines) > 3:
                offenders.append(f"{path.name}:{body_start}")
    return offenders


def test_workflows_do_not_inline_long_shell_programs():
    assert _long_inline_run_blocks() == []


def test_pr_always_runs_reusable_alembic_and_v2_integration_checks():
    workflow = _workflow("pr.yml")
    alembic_job = workflow[workflow.index("  alembic-v2-check:") :]
    alembic_job = alembic_job[: alembic_job.index("\n  v2-integration-check:")]
    integration_job = workflow[workflow.index("  v2-integration-check:") :]
    integration_job = integration_job[: integration_job.index("\n  check-changelog:")]

    assert "alembic-v1-check:" in workflow
    assert "uses: ./.github/workflows/alembic-v1-check.yml" in workflow
    assert "detect-v1-alembic-changes:" not in workflow
    assert "needs.detect-v1-alembic-changes" not in workflow
    assert "detect-v2-platform-changes:" not in workflow
    assert "dorny/paths-filter" not in workflow
    assert "alembic-v2-check:" in workflow
    assert "uses: ./.github/workflows/alembic-v2-check.yml" in alembic_job
    assert "CODECOV_TOKEN" not in alembic_job
    assert "v2-integration-check:" in workflow
    assert "uses: ./.github/workflows/v2-integration-check.yml" in integration_job
    # The integration tests' coverage is uploaded by a job of pr.yml, so the
    # reusable workflow gets no Codecov token.
    assert "CODECOV_TOKEN" not in integration_job
    assert "needs:" not in alembic_job
    assert "needs:" not in integration_job
    # The only condition allowed is the stacked-PR one: these checks run on
    # every PR that isn't stacked and on the lowest unmerged PR of a stack, and
    # CI complete, which needs them, fails on the others
    # (tests/unit/test_ci_complete_gate.py).
    assert _job_conditions(alembic_job) == [STACKED_PR_CONDITION]
    assert _job_conditions(integration_job) == [STACKED_PR_CONDITION]


def test_push_requires_schema_and_v2_integration_checks_before_versioning():
    workflow = _workflow("push.yml")
    versioning_job = workflow[workflow.index("  versioning:") :]
    versioning_job = versioning_job[: versioning_job.index("\n  publish-git-tag:")]
    tag_job = workflow[workflow.index("  publish-git-tag:") :]
    tag_job = tag_job[: tag_job.index("\n  migrate-v1-staging-cloud-sql:")]

    assert "lint:" in workflow
    assert "alembic-v1-check:" in workflow
    assert "uses: ./.github/workflows/alembic-v1-check.yml" in workflow
    assert "alembic-v2-check:" in workflow
    assert "uses: ./.github/workflows/alembic-v2-check.yml" in workflow
    assert "v2-integration-check:" in workflow
    assert "uses: ./.github/workflows/v2-integration-check.yml" in workflow
    # A Codecov upload is no release's prerequisite: a job nothing waits for
    # uploads the integration tests' coverage (tests/unit/test_codecov_coverage.py).
    assert "CODECOV_TOKEN: ${{ secrets.CODECOV_TOKEN }}" not in workflow
    for required_job in (
        "lint",
        "alembic-v1-check",
        "alembic-v2-check",
        "v2-integration-check",
    ):
        assert f"- {required_job}" in versioning_job
        assert f"- {required_job}" in tag_job
    assert "github.repository == 'PolicyEngine/policyengine-uk'" not in workflow


def test_versioning_refreshes_the_lock_after_bumping_the_project_version():
    workflow = _workflow("push.yml")
    versioning_job = workflow[workflow.index("  versioning:") :]
    versioning_job = versioning_job[: versioning_job.index("\n  publish-git-tag:")]
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    changelog_target = makefile[makefile.index("changelog:") :]

    assert "uses: astral-sh/setup-uv@v6" in versioning_job
    assert 'version: "0.13.4"' in versioning_job
    assert versioning_job.index("python .github/bump_version.py") < (
        versioning_job.index("uv lock")
    )
    assert versioning_job.index("uv lock") < (
        versioning_job.index("bash .github/scripts/build_changelog.sh")
    )
    assert "towncrier build" in (REPO / ".github/scripts/build_changelog.sh").read_text(
        encoding="utf-8"
    )
    assert changelog_target.index("python .github/bump_version.py") < (
        changelog_target.index("uv lock")
    )
    assert changelog_target.index("uv lock") < changelog_target.index("towncrier build")


def test_release_migration_runs_in_the_locked_python_environment():
    workflow = _workflow("migrate-v1-cloud-sql.yml")
    orchestration_script = (
        REPO / ".github" / "scripts" / "migrate_v1_cloud_sql.sh"
    ).read_text(encoding="utf-8")
    python_commands = re.findall(
        r"^.*\bpython scripts/.*$", orchestration_script, flags=re.MULTILINE
    )

    assert "run: uv sync --frozen" in workflow
    assert "pip install" not in workflow
    assert "bash .github/scripts/migrate_v1_cloud_sql.sh" in workflow
    assert len(python_commands) == 3
    assert all(
        "uv run --frozen python scripts/v1_database_migration.py" in python_command
        for python_command in python_commands
    ), python_commands


def test_reusable_alembic_check_uses_only_disposable_mysql():
    workflow = _workflow("alembic-v1-check.yml")

    assert "workflow_call:" in workflow
    assert "workflow_dispatch:" in workflow
    assert "mysql:8.4" in workflow
    assert "policyengine_alembic_test" in workflow
    assert "alembic-v1.ini" in workflow
    assert "STAGE7_EXISTING_DATABASE_URL" not in workflow
    assert "POLICYENGINE_DB_MIGRATION_PASSWORD" not in workflow


def test_reusable_alembic_check_uses_the_locked_python_environment():
    workflow = _workflow("alembic-v1-check.yml")

    assert "run: make install" in workflow
    assert "uv run --frozen --extra dev python -m pytest" in workflow
    assert workflow.count("uv run --frozen --extra dev python -m alembic") == 2
    assert "pip install" not in workflow


def test_reusable_v2_alembic_check_uses_only_disposable_postgres():
    workflow = _workflow("alembic-v2-check.yml")
    lifecycle_script = (
        REPO / ".github" / "scripts" / "test_alembic_v2_lifecycle.sh"
    ).read_text(encoding="utf-8")

    assert "workflow_call:" in workflow
    assert "workflow_dispatch:" in workflow
    assert "postgres:17" in workflow
    assert "V2_ALEMBIC_DISPOSABLE_TEST" in workflow
    assert "alembic-v2.ini" in workflow
    assert "bash .github/scripts/test_alembic_v2_lifecycle.sh" in workflow
    assert "test_alembic_v2.py" in lifecycle_script
    assert "test_alembic_v2_revisions.py" in lifecycle_script
    assert "test_alembic_v2_dynamic_revisions.py" in lifecycle_script
    assert "test_alembic_v2_lifecycle.py" in lifecycle_script
    assert "test_alembic_v2_catalog_tables.py" in lifecycle_script
    assert "test_alembic_v2_simulation_runs.py" in lifecycle_script
    assert "test_alembic_v2_saved_item_keys.py" in lifecycle_script
    assert "test_alembic_v2_user_types.py" in lifecycle_script
    assert "test_alembic_v2_withheld_area_codes.py" in lifecycle_script
    assert "test_alembic_v2_shared_report_keys.py" in lifecycle_script
    assert "test_alembic_v2_cliff_impacts.py" in lifecycle_script
    assert "test_alembic_v2_dynamics.py" in lifecycle_script
    assert "test_alembic_v2_report_column_drops.py" in lifecycle_script
    assert "test_alembic_v2_user_dynamics.py" in lifecycle_script
    assert "test_alembic_v2_dynamic_parameter_tables.py" in lifecycle_script
    assert "test_alembic_v2_parameter_values_dynamic_id_drop.py" in lifecycle_script
    assert "test_alembic_v2_published_reports.py" in lifecycle_script
    assert "test_alembic_v2_household_job_revisions.py" in lifecycle_script
    assert "test_alembic_v2_inline_household_jobs.py" in lifecycle_script
    assert "test_alembic_v2_published_report_images.py" in lifecycle_script
    assert "test_alembic_v2_published_reports_one_table.py" in lifecycle_script
    assert "test_alembic_v2_published_report_image_credits.py" in lifecycle_script
    assert "test_alembic_v2_saved_report_current_runs.py" in lifecycle_script
    assert "test_alembic_v2_report_revisions.py" in lifecycle_script
    assert "test_alembic_v2_report_types.py" in lifecycle_script
    assert "test_alembic_v2_household_run_revisions.py" in lifecycle_script
    assert "test_alembic_v2_household_run_tables.py" in lifecycle_script
    assert "test_alembic_v2_user_report_user_household_revisions.py" in (
        lifecycle_script
    )
    assert "test_alembic_v2_user_report_user_households.py" in lifecycle_script
    assert "redis:7.2-alpine" not in workflow
    assert "RUNTIME_CACHE_TEST_URL" not in workflow
    assert "test_v2_catalog_installed.py" not in workflow
    assert "test_v2_catalog_publication.py" not in workflow
    assert "test_v2_metadata_routes.py" not in workflow
    assert "test_v2_catalog_publication_qualification.py" not in workflow
    assert "test_runtime_cache_redis.py" not in workflow
    assert "coverage run" not in workflow
    assert "codecov/codecov-action" not in workflow


def test_reusable_v2_integration_check_runs_shared_report_rows_as_managed_roles():
    """The shared-report tests run after the managed roles get their privileges."""
    workflow = _workflow("v2-integration-check.yml")

    assert workflow.index("reconcile_v2_privileges.py apply") < workflow.index(
        "test_v2_shared_report_rows.py"
    )


def test_reusable_v2_integration_check_runs_the_users_report_run_tests():
    """Reading a report by run, users' run records and saved reports' current runs.

    The routes linking user-household associations to a user-report
    association run with them. They run as the runtime role, after the
    managed roles get their privileges.
    """
    workflow = _workflow("v2-integration-check.yml")

    privileges_applied = workflow.index("reconcile_v2_privileges.py apply")
    for module in (
        "test_v2_report_reads_by_run.py",
        "test_v2_user_report_runs.py",
        "test_v2_user_report_run_requesters.py",
        "test_v2_user_budget_window_runs.py",
        "test_v2_forced_report_reruns.py",
        "test_v2_user_report_views.py",
        "test_v2_saved_report_current_runs.py",
        "test_v2_user_report_households.py",
    ):
        assert module in workflow, module
        assert privileges_applied < workflow.index(module), module


def test_the_archived_user_association_tests_run_in_ci() -> None:
    """The revision's test runs in the lifecycle job; the routes' test after privileges.

    The revision's test downgrades and upgrades the schema, which would drop
    columns the integration job granted privileges on, so it runs in the
    lifecycle job, after the run-choice revision's test.
    """
    lifecycle_script = (
        REPO / ".github" / "scripts" / "test_alembic_v2_lifecycle.sh"
    ).read_text(encoding="utf-8")
    workflow = _workflow("v2-integration-check.yml")
    revision_test = "tests/integration/test_alembic_v2_user_association_archive.py"
    routes_test = "tests/integration/test_v2_user_association_archive.py"

    assert revision_test in lifecycle_script
    assert lifecycle_script.index(
        "tests/integration/test_alembic_v2_user_report_run_choice.py"
    ) < lifecycle_script.index(revision_test)
    assert revision_test not in workflow
    assert workflow.index("reconcile_v2_privileges.py apply") < workflow.index(
        routes_test
    )


def test_reusable_v2_integration_check_runs_the_dynamic_persistence_tests():
    """The dynamic persistence tests run after the managed roles get their privileges.

    The dynamics revision's migration tests downgrade and upgrade the schema,
    which would drop tables the job granted privileges on, so they run in the
    lifecycle job instead.
    """
    workflow = _workflow("v2-integration-check.yml")

    privileges_applied = workflow.index("reconcile_v2_privileges.py apply")
    assert privileges_applied < workflow.index("test_v2_dynamic_persistence.py")
    assert "test_alembic_v2_dynamics.py" not in workflow


def test_reusable_v2_integration_check_runs_the_persistent_migration_target_tests() -> (
    None
):
    """The persistent target checks run after the managed roles get their privileges.

    They act as temporary roles through ``v2_sessions_as_role``, as the other
    tests in their step act as roles.
    """
    workflow = _workflow("v2-integration-check.yml")

    privileges_applied = workflow.index("reconcile_v2_privileges.py apply")
    assert privileges_applied < workflow.index(
        "tests/integration/test_v2_migration_target_persistent.py"
    )


def test_reusable_v2_integration_check_uses_disposable_databases_and_coverage():
    workflow = _workflow("v2-integration-check.yml")

    assert "workflow_call:" in workflow
    assert "workflow_dispatch:" in workflow
    assert "mysql:8.4" in workflow
    assert "postgres:17" in workflow
    assert "redis:7.2-alpine" in workflow
    assert "ALEMBIC_DATABASE_URL" in workflow
    assert "V2_ALEMBIC_DISPOSABLE_TEST" in workflow
    assert "RUNTIME_CACHE_TEST_URL" in workflow
    assert "alembic -c alembic-v1.ini upgrade head" in workflow
    assert "alembic -c alembic-v2.ini upgrade head" in workflow
    assert "test_alembic_v2_lifecycle.sh" not in workflow
    assert "test_v2_catalog_installed_folders.py" in workflow
    assert "test_v2_catalog_publication.py" in workflow
    assert "test_v2_catalog_publication_time_periods.py" in workflow
    assert "test_v2_catalog_publication_pruning.py" in workflow
    assert "test_v2_catalog_spm_availability.py" in workflow
    assert "test_v2_metadata_routes.py" in workflow
    assert "test_v2_country_routes.py" in workflow
    assert "test_v2_report_reads.py" in workflow
    assert "test_v2_report_creation.py" in workflow
    assert "test_v2_budget_window_report_reads.py" in workflow
    assert "test_v2_budget_window_report_creation.py" in workflow
    assert "test_v2_report_runs.py" in workflow
    assert "test_v2_saved_detailed_save_records.py" in workflow
    assert "test_v2_saved_budget_window_reports.py" in workflow
    assert "test_v2_policy_persistence.py" in workflow
    assert "test_v1_policy_dual_write.py" in workflow
    assert "test_mysql_policy_dual_write.py" in workflow
    assert "test_v2_user_policy_mirroring.py" in workflow
    assert "test_v1_user_policy_dual_write.py" in workflow
    assert "test_v2_user_identity_persistence.py" in workflow
    assert "test_v2_user_type_persistence.py" in workflow
    assert "test_v2_privilege_reconciliation.py" in workflow
    assert "test_v2_simulation_role_privileges.py" in workflow
    assert "test_v2_household_persistence.py" in workflow
    assert "test_v1_household_dual_write.py" in workflow
    assert "test_mysql_household_spm_dual_write.py" in workflow
    assert "test_v2_household_calculation_reads.py" in workflow
    assert "test_v2_household_reports.py" in workflow
    assert "test_mysql_update_row_counts.py" in workflow
    assert "test_mysql_complete_results.py" in workflow
    assert "test_runtime_cache_redis.py" in workflow
    # The steps run coverage and pytest, which only the dev extra declares;
    # the default environment no longer brings coverage in.
    assert "uv sync --frozen --extra dev" in workflow
    assert workflow.count("coverage run --branch") == 1
    assert workflow.count("coverage run -a --branch") == 7
    assert "coverage xml -i -o coverage-v2.xml" in workflow
    # The report goes to the calling workflow as an artifact, and a job there
    # uploads it to Codecov.
    assert "codecov/codecov-action" not in workflow
    assert "name: integration-coverage" in workflow
    assert "path: coverage-v2.xml" in workflow


def test_v2_integration_check_grants_and_verifies_privileges_before_tests():
    workflow = _workflow("v2-integration-check.yml")

    schema_upgrade = workflow.index("alembic -c alembic-v2.ini upgrade head")
    grant = workflow.index(
        "scripts/reconcile_v2_privileges.py apply --create-missing-roles"
    )
    verify = workflow.index("scripts/reconcile_v2_privileges.py verify")
    first_test = workflow.index("pytest")

    assert "      DEPLOYMENT_ENVIRONMENT: test\n" in workflow
    assert schema_upgrade < grant < verify < first_test


def test_release_migration_fails_closed_before_cloud_run_deploy():
    workflow = _workflow("push.yml")
    orchestration_script = (
        REPO / ".github" / "scripts" / "migrate_v1_cloud_sql.sh"
    ).read_text(encoding="utf-8")

    assert "migrate-v1-staging-cloud-sql:" in workflow
    assert "migrate-v1-production-cloud-sql:" in workflow
    assert "--mode state" in orchestration_script
    assert "--mode upgrade" in orchestration_script
    assert "--mode verify-head" in orchestration_script
    assert "database is unversioned" in orchestration_script
    assert "create_cloud_sql_backup.sh" in orchestration_script

    cloud_run_job = workflow[workflow.index("  deploy-cloud-run-staging:") :]
    cloud_run_job = re.split(r"\n(?=  \S)", cloud_run_job, maxsplit=1)[0]
    # The staging deploy needs the schema upgrade and the release tests, which
    # run in their own job beside it
    # (tests/unit/test_cloud_run_push_workflow.py).
    assert "- migrate-v1-staging-cloud-sql" in cloud_run_job
    assert "- release-tests" in cloud_run_job
    assert "bash .github/scripts/run_release_tests.sh" not in cloud_run_job


def test_cloud_sql_workflow_uses_oidc_and_separate_database_credentials():
    migration_job = _workflow("migrate-v1-cloud-sql.yml")
    orchestration_script = (
        REPO / ".github" / "scripts" / "migrate_v1_cloud_sql.sh"
    ).read_text(encoding="utf-8")

    assert "google-github-actions/auth@v2" in migration_job
    assert "GCP_DB_MIGRATION_SERVICE_ACCOUNT" in migration_job
    assert "migrate_v1_cloud_sql.sh" in migration_job
    assert "prepare_v1_database_urls.sh" not in migration_job
    assert "GITHUB_ENV" not in orchestration_script
    assert "secrets.POLICYENGINE_DB_READONLY_PASSWORD" not in migration_job
    assert "secrets.POLICYENGINE_DB_MIGRATION_PASSWORD" not in migration_job
    assert (
        "POLICYENGINE_DB_PASSWORD: ${{ secrets.POLICYENGINE_DB_PASSWORD }}"
        not in migration_job
    )


def test_database_environment_validation_rejects_production_credentials_in_staging():
    result = subprocess.run(
        ["bash", ".github/scripts/validate_database_environment.sh", "cloud-sql"],
        cwd=REPO,
        env={
            **os.environ,
            "DEPLOYMENT_ENVIRONMENT": "staging",
            "POLICYENGINE_DB_INSTANCE_CONNECTION_NAME": (
                "project:region:staging-instance"
            ),
            "PRODUCTION_POLICYENGINE_DB_INSTANCE_CONNECTION_NAME": (
                "project:region:production-instance"
            ),
            "POLICYENGINE_DB_READONLY_PASSWORD_SECRET": "production-readonly",
            "POLICYENGINE_DB_MIGRATION_PASSWORD_SECRET": "staging-migration",
            "PRODUCTION_POLICYENGINE_DB_READONLY_PASSWORD_SECRET": (
                "production-readonly"
            ),
            "PRODUCTION_POLICYENGINE_DB_MIGRATION_PASSWORD_SECRET": (
                "production-migration"
            ),
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "must be distinct from production" in result.stderr


def _write_fake_migration_commands(tmp_path: Path) -> tuple[Path, Path]:
    bin_path = tmp_path / "bin"
    bin_path.mkdir()
    gcloud_path = bin_path / "gcloud"
    gcloud_path.write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s\\n" "$*" >> "${GCLOUD_CALLS}"\n'
        'if [[ "$*" == *"readonly-password"* ]]; then\n'
        '  printf "reader-p@ss\\n"\n'
        'elif [[ "$*" == *"migration-password"* ]]; then\n'
        '  printf "migrator-p@ss\\n"\n'
        'elif [[ "$*" == *"sql backups list"* ]]; then\n'
        '  printf "backup-123\\n"\n'
        "fi\n",
        encoding="utf-8",
    )
    gcloud_path.chmod(0o755)

    # The script runs every Python command through uv run --frozen. The fake
    # uv fails unless it receives the fetched passwords and none of the
    # job-level database URLs the script unsets.
    uv_path = bin_path / "uv"
    uv_path.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "${POLICYENGINE_DB_READONLY_PASSWORD:-}" == reader-p@ss ]] || exit 91\n'
        '[[ "${POLICYENGINE_DB_MIGRATION_PASSWORD:-}" == migrator-p@ss ]] || exit 92\n'
        '[[ -z "${STAGE7_EXISTING_DATABASE_URL+set}" ]] || exit 93\n'
        '[[ -z "${ALEMBIC_DATABASE_URL+set}" ]] || exit 94\n'
        'printf "%s\\n" "$*" >> "${UV_CALLS}"\n'
        'if [[ "$*" == *"--mode state"* ]]; then\n'
        '  printf "%s\\n" "${DATABASE_STATE}"\n'
        "fi\n",
        encoding="utf-8",
    )
    uv_path.chmod(0o755)
    return bin_path, gcloud_path


def _run_migration_orchestrator(tmp_path: Path, database_state: str):
    bin_path, _ = _write_fake_migration_commands(tmp_path)
    uv_calls = tmp_path / "uv-calls"
    gcloud_calls = tmp_path / "gcloud-calls"
    result = subprocess.run(
        ["bash", ".github/scripts/migrate_v1_cloud_sql.sh"],
        cwd=REPO,
        env={
            **os.environ,
            "DATABASE_STATE": database_state,
            "GCLOUD_CALLS": str(gcloud_calls),
            "UV_CALLS": str(uv_calls),
            # A job-level URL must never reach the migration commands.
            "STAGE7_EXISTING_DATABASE_URL": "mysql+pymysql://job:url@db/state",
            "ALEMBIC_DATABASE_URL": "mysql+pymysql://job:url@db/upgrade",
            "POLICYENGINE_DB_INSTANCE_CONNECTION_NAME": "project:region:instance",
            "PRODUCTION_POLICYENGINE_DB_INSTANCE_CONNECTION_NAME": (
                "project:region:instance"
            ),
            "DEPLOYMENT_ENVIRONMENT": "production",
            "POLICYENGINE_DB_READONLY_PASSWORD_SECRET": (
                "policyengine-api-prod-db-readonly-password"
            ),
            "POLICYENGINE_DB_MIGRATION_PASSWORD_SECRET": (
                "policyengine-api-prod-db-migration-password"
            ),
            "PRODUCTION_POLICYENGINE_DB_READONLY_PASSWORD_SECRET": (
                "policyengine-api-prod-db-readonly-password"
            ),
            "PRODUCTION_POLICYENGINE_DB_MIGRATION_PASSWORD_SECRET": (
                "policyengine-api-prod-db-migration-password"
            ),
            "PATH": f"{bin_path}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, uv_calls, gcloud_calls


def test_migration_orchestrator_keeps_credentials_local_and_upgrades_pending_schema(
    tmp_path,
):
    result, uv_calls, gcloud_calls = _run_migration_orchestrator(tmp_path, "pending")

    assert result.returncode == 0, result.stderr
    assert "::add-mask::reader-p@ss" in result.stdout
    assert "::add-mask::migrator-p@ss" in result.stdout
    assert "STAGE7_EXISTING_DATABASE_URL" not in result.stdout
    assert "ALEMBIC_DATABASE_URL" not in result.stdout
    calls = uv_calls.read_text(encoding="utf-8").splitlines()
    assert calls == [
        f"{LOCKED_MIGRATION_COMMAND} --mode state",
        f"{LOCKED_MIGRATION_COMMAND} --mode upgrade --backup-id backup-123",
        f"{LOCKED_MIGRATION_COMMAND} --mode verify-head",
    ]
    assert "sql backups create" in gcloud_calls.read_text(encoding="utf-8")


def test_migration_orchestrator_skips_backup_and_upgrade_at_head(tmp_path):
    result, uv_calls, gcloud_calls = _run_migration_orchestrator(tmp_path, "head")

    assert result.returncode == 0, result.stderr
    assert uv_calls.read_text(encoding="utf-8").splitlines() == [
        f"{LOCKED_MIGRATION_COMMAND} --mode state",
        f"{LOCKED_MIGRATION_COMMAND} --mode verify-head",
    ]
    assert "sql backups create" not in gcloud_calls.read_text(encoding="utf-8")


@pytest.mark.parametrize("database_state", ["unversioned", "invalid"])
def test_migration_orchestrator_refuses_unsafe_database_states(
    tmp_path,
    database_state,
):
    result, uv_calls, gcloud_calls = _run_migration_orchestrator(
        tmp_path, database_state
    )

    assert result.returncode != 0
    assert "automatic baseline stamping is disabled" in result.stderr
    assert uv_calls.read_text(encoding="utf-8").splitlines() == [
        f"{LOCKED_MIGRATION_COMMAND} --mode state"
    ]
    assert "sql backups create" not in gcloud_calls.read_text(encoding="utf-8")


def test_backup_helper_recovers_and_verifies_the_created_backup_id():
    script = (REPO / ".github" / "scripts" / "create_cloud_sql_backup.sh").read_text(
        encoding="utf-8"
    )

    assert "GITHUB_RUN_ID" in script
    assert "gcloud sql backups create" in script
    assert "gcloud sql backups list" in script
    assert "status=SUCCESSFUL" in script
    assert "GITHUB_OUTPUT" not in script
    assert script.index("gcloud sql backups create") < script.index(
        "gcloud sql backups list"
    )


def test_v1_and_future_v2_alembic_domains_are_explicitly_separate():
    assert (REPO / "alembic-v1.ini").exists()
    assert (REPO / "migrations" / "v1" / "env.py").exists()

    guidance = REPO / "docs" / "engineering" / "skills" / "alembic-migrations.md"
    text = guidance.read_text(encoding="utf-8")
    assert "alembic-v1.ini" in text
    assert "migrations/v1" in text
    assert "Supabase/Postgres" in text
    assert "separate revision chain" in text


def test_changelog_builds_with_the_locked_towncrier():
    workflow = _workflow("push.yml")
    versioning_job = workflow[workflow.index("  versioning:") :]
    versioning_job = versioning_job[: versioning_job.index("\n  publish-git-tag:")]
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    changelog_target = makefile[makefile.index("changelog:") :]
    build_script = (REPO / ".github/scripts/build_changelog.sh").read_text(
        encoding="utf-8"
    )

    assert "pip install" not in versioning_job
    assert 'UV_PYTHON: "3.12"' in versioning_job
    assert "uv run --frozen --extra dev towncrier build" in build_script
    assert "uv run --frozen --extra dev towncrier build" in changelog_target


def test_reusable_v2_integration_check_runs_published_reports() -> None:
    """Published reports are tested as API v1's runtime role on PostgreSQL."""
    workflow = _workflow("v2-integration-check.yml")

    assert "tests/integration/test_v2_published_reports.py" in workflow
