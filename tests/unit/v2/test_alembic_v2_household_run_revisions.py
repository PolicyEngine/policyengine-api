"""Unit checks of the household run tables revision of the API v2 Alembic chain.

The revision that adds household runs' variables and extra calculations, and
the links from an economy report's saved row to household reports' saved rows
(6ec3d17299b6). As in ``test_alembic_v2_revisions``, where the chain's order
is checked, these tests read the revision file and check the operations it
runs.
"""

import re
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from policyengine_api.constants import REPO
from tests.unit.v2.test_alembic_v2_revisions import (
    HOUSEHOLD_RUN_TABLES_REVISION,
    SAVED_REPORT_CURRENT_RUNS_REVISION,
)

NEW_TABLES = [
    "household_run_calculations",
    "household_run_variables",
    "user_report_household_reports",
]
# Each new unique constraint, which the new tables' composite keys refer to,
# and its table.
NEW_UNIQUE_CONSTRAINTS = [
    ("uq_simulation_runs_id_simulation", "simulation_runs"),
    ("uq_simulations_id_type", "simulations"),
    ("uq_user_report_associations_id_user_country", "user_report_associations"),
]


def _revision_text() -> str:
    """Return the text of the one revision whose parent is the current runs one."""
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == SAVED_REPORT_CURRENT_RUNS_REVISION
    ]
    assert [child.revision for child in children] == [HOUSEHOLD_RUN_TABLES_REVISION]
    assert children[0].path is not None
    return Path(children[0].path).read_text(encoding="utf-8")


def test_household_run_tables_revision_is_generated_with_two_corrections() -> None:
    """Three tables and three unique constraints, generated with two corrections.

    It is generated, with its ID chosen through ``--rev-id``. The new tables'
    ``simulation_type`` and ``status`` reuse the existing enum types instead
    of creating them again, and the unique constraints the new tables' keys
    refer to are created before the tables and dropped after them. It writes
    no data and changes no column; the downgrade removes exactly what the
    upgrade adds.
    """
    revision = _revision_text()
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {HOUSEHOLD_RUN_TABLES_REVISION}" in revision
    )
    assert sorted(re.findall(r"op\.create_table\('(\w+)'", upgrade)) == NEW_TABLES
    assert sorted(re.findall(r"op\.drop_table\('(\w+)'\)", downgrade)) == NEW_TABLES
    assert (
        sorted(re.findall(r"op\.create_unique_constraint\('(\w+)', '(\w+)'", upgrade))
        == NEW_UNIQUE_CONSTRAINTS
    )
    assert (
        sorted(
            re.findall(
                r"op\.drop_constraint\('(\w+)', '(\w+)', type_='unique'\)", downgrade
            )
        )
        == NEW_UNIQUE_CONSTRAINTS
    )
    # The keys need the unique constraints they refer to.
    assert upgrade.rindex("op.create_unique_constraint(") < upgrade.index(
        "op.create_table("
    )
    assert downgrade.rindex("op.drop_table(") < downgrade.index("op.drop_constraint(")
    # Each enum column reuses its type: simulation_type twice, status once.
    assert "sa.Enum(" not in upgrade
    assert upgrade.count("create_type=False") == 3
    assert upgrade.count("name='v2_simulation_type'") == 2
    assert upgrade.count("name='v2_simulation_status'") == 1
    for body in (upgrade, downgrade):
        for operation in (
            "op.execute(",
            "op.bulk_insert(",
            "op.alter_column(",
            "op.add_column(",
            "op.drop_column(",
            ".drop(",
        ):
            assert operation not in body, operation
