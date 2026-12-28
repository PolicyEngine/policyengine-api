#!/usr/bin/env bash

set -euo pipefail

uv run --frozen --extra dev pytest -q \
  tests/unit/v2/test_alembic_v2.py \
  tests/unit/v2/test_alembic_v2_revisions.py \
  tests/unit/v2/test_alembic_v2_dynamic_revisions.py \
  tests/unit/v2/test_alembic_v2_household_job_revisions.py \
  tests/unit/v2/test_alembic_v2_report_revisions.py \
  tests/unit/v2/test_alembic_v2_household_run_revisions.py \
  tests/unit/v2/test_alembic_v2_user_report_user_household_revisions.py \
  tests/integration/test_alembic_v2_lifecycle.py \
  tests/integration/test_alembic_v2_catalog_tables.py \
  tests/integration/test_alembic_v2_simulation_runs.py \
  tests/integration/test_alembic_v2_saved_item_keys.py \
  tests/integration/test_alembic_v2_user_types.py \
  tests/integration/test_alembic_v2_withheld_area_codes.py \
  tests/integration/test_alembic_v2_shared_report_keys.py \
  tests/integration/test_alembic_v2_cliff_impacts.py \
  tests/integration/test_alembic_v2_dynamics.py \
  tests/integration/test_alembic_v2_report_column_drops.py \
  tests/integration/test_alembic_v2_user_dynamics.py \
  tests/integration/test_alembic_v2_dynamic_parameter_tables.py \
  tests/integration/test_alembic_v2_parameter_values_dynamic_id_drop.py \
  tests/integration/test_alembic_v2_published_reports.py \
  tests/integration/test_alembic_v2_inline_household_jobs.py \
  tests/integration/test_alembic_v2_published_report_images.py \
  tests/integration/test_alembic_v2_saved_report_current_runs.py \
  tests/integration/test_alembic_v2_report_types.py \
  tests/integration/test_alembic_v2_household_run_tables.py \
  tests/integration/test_alembic_v2_team_reports.py \
  tests/integration/test_alembic_v2_user_report_user_households.py \
  tests/integration/test_alembic_v2_user_report_run_choice.py \
  tests/integration/test_alembic_v2_user_association_archive.py \
  tests/integration/test_alembic_v2_user_report_show_households.py \
  tests/integration/test_alembic_v2_published_reports_one_table.py \
  tests/integration/test_alembic_v2_published_report_image_credits.py
