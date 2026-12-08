"""Unit checks of the API v2 revision that adds ``user_report_user_households``.

The revision that adds the table (272001a4bb0f): each
row links one user-household association to one society-wide user-report
association for one year, and names the household report calculated for it
and that report's current run. It drops D2 · 3a's
``user_report_household_reports``, which nothing read or wrote, and gives
``user_household_associations`` the unique constraint on ``(id, user_id,
country_id)`` that one of the new table's keys refers to. As in
``test_alembic_v2_revisions``, where the chain's order is checked, these tests
read the revision file and check the operations it runs.
"""

import re
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from policyengine_api.constants import REPO
from tests.unit.v2.test_alembic_v2_revisions import (
    HOUSEHOLD_RUN_TABLES_REVISION,
    USER_REPORT_USER_HOUSEHOLDS_REVISION,
)

NEW_TABLE = "user_report_user_households"
DROPPED_TABLE = "user_report_household_reports"
# The new unique constraint, which the new table's key to user-household
# associations refers to, and its table.
NEW_UNIQUE_CONSTRAINT = (
    "uq_user_household_associations_id_user_country",
    "user_household_associations",
)
# The new table's keys to the two associations, which PostgreSQL checks when
# the transaction commits.
DEFERRED_KEYS = [
    "fk_user_report_user_households_user_household",
    "fk_user_report_user_households_user_report",
]


def _revision_text() -> str:
    """Return the text of the one revision whose parent is the household run one."""
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == HOUSEHOLD_RUN_TABLES_REVISION
    ]
    assert [child.revision for child in children] == [
        USER_REPORT_USER_HOUSEHOLDS_REVISION
    ]
    assert children[0].path is not None
    return Path(children[0].path).read_text(encoding="utf-8")


def test_user_report_user_households_revision_is_generated_with_one_correction() -> (
    None
):
    """One table added, one dropped and one unique constraint, with one correction.

    It is generated, with its ID chosen through ``--rev-id``. The unique
    constraint the new table's key refers to is created before the table and
    dropped after it. The new table's keys to the two associations are
    deferred; the dropped table, which the downgrade creates again, had no
    deferred key. It writes no data and changes no column; the downgrade
    removes exactly what the upgrade adds and restores what it drops.
    """
    revision = _revision_text()
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {USER_REPORT_USER_HOUSEHOLDS_REVISION}" in revision
    )
    assert re.findall(r"op\.create_table\('(\w+)'", upgrade) == [NEW_TABLE]
    assert re.findall(r"op\.drop_table\('(\w+)'\)", upgrade) == [DROPPED_TABLE]
    assert re.findall(r"op\.create_table\('(\w+)'", downgrade) == [DROPPED_TABLE]
    assert re.findall(r"op\.drop_table\('(\w+)'\)", downgrade) == [NEW_TABLE]
    assert re.findall(r"op\.create_unique_constraint\('(\w+)', '(\w+)'", upgrade) == [
        NEW_UNIQUE_CONSTRAINT
    ]
    assert re.findall(
        r"op\.drop_constraint\('(\w+)', '(\w+)', type_='unique'\)", downgrade
    ) == [NEW_UNIQUE_CONSTRAINT]
    # The new table's key needs the unique constraint it refers to.
    assert upgrade.index("op.create_unique_constraint(") < upgrade.index(
        f"op.create_table('{NEW_TABLE}'"
    )
    assert downgrade.index(f"op.drop_table('{NEW_TABLE}')") < downgrade.index(
        "op.drop_constraint("
    )
    assert (
        sorted(
            re.findall(
                r"name='(\w+)'[^)]*initially='DEFERRED', deferrable=True\)", upgrade
            )
        )
        == DEFERRED_KEYS
    )
    assert upgrade.count("deferrable=True") == len(DEFERRED_KEYS)
    assert "deferrable" not in downgrade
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
