"""Unit checks of the household job revisions of the API v2 Alembic chain.

The revision that lets a household job hold a household sent in the request
(b2d498bf5fa3). As in ``test_alembic_v2_revisions``, where the chain's order
is checked, these tests read the revision file and check the operations it
runs.
"""

import re

from policyengine_api.constants import REPO
from tests.unit.v2.test_alembic_v2_revisions import (
    INLINE_HOUSEHOLD_JOBS_REVISION,
    PARAMETER_VALUES_DYNAMIC_ID_DROP_REVISION,
)

# A table, column or constraint name as an operation's argument, through
# op.f() or not.
QUOTED_NAME = r"""(?:op\.f\()?["'](\w+)["']\)?"""


def _operations(body: str) -> list[str]:
    return sorted(name for name in re.findall(r"op\.\w+", body) if name != "op.f")


def test_inline_household_jobs_revision_is_generated_with_no_corrections() -> None:
    """Two nullable JSON columns, a nullable household ID and three checks.

    It is generated, with its ID chosen through ``--rev-id``, after
    ``HouseholdJob`` gained ``household_situation`` and
    ``policy_parameter_values``, an optional ``household_id`` and three
    checks. It writes no data; the downgrade drops what the upgrade added and
    makes ``household_id`` required again.
    """
    (path,) = (REPO / "migrations/v2/versions").glob(
        f"{INLINE_HOUSEHOLD_JOBS_REVISION}_*.py"
    )
    revision = path.read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {INLINE_HOUSEHOLD_JOBS_REVISION}"
    ) in revision
    parent = PARAMETER_VALUES_DYNAMIC_ID_DROP_REVISION
    assert re.search(
        rf"""down_revision: Union\[str, None\] = ["']{parent}["']""", revision
    )
    assert "correction" not in revision.lower()
    assert _operations(upgrade) == [
        "op.add_column",
        "op.add_column",
        "op.alter_column",
        "op.create_check_constraint",
        "op.create_check_constraint",
        "op.create_check_constraint",
    ]
    assert _operations(downgrade) == [
        "op.alter_column",
        "op.drop_column",
        "op.drop_column",
        "op.drop_constraint",
        "op.drop_constraint",
        "op.drop_constraint",
    ]
    added_columns = re.findall(
        rf"op\.add_column\(\s*{QUOTED_NAME},\s*sa\.Column\({QUOTED_NAME},"
        r"\s*sa\.JSON\(none_as_null=True\),\s*nullable=True\)",
        upgrade,
    )
    assert sorted(added_columns) == [
        ("household_jobs", "household_situation"),
        ("household_jobs", "policy_parameter_values"),
    ]
    assert re.search(
        r"""op\.alter_column\(\s*["']household_jobs["'],\s*["']household_id["'],"""
        r"""\s*existing_type=sa\.UUID\(\),\s*nullable=True\)""",
        upgrade,
    )
    assert re.search(
        r"""op\.alter_column\(\s*["']household_jobs["'],\s*["']household_id["'],"""
        r"""\s*existing_type=sa\.UUID\(\),\s*nullable=False\)""",
        downgrade,
    )
    checks = sorted(
        re.findall(rf"op\.create_check_constraint\(\s*{QUOTED_NAME}", upgrade)
    )
    assert checks == [
        "ck_household_jobs_household_situation_object",
        "ck_household_jobs_inline_policy",
        "ck_household_jobs_one_household_source",
    ]
    assert (
        sorted(re.findall(rf"op\.drop_constraint\(\s*{QUOTED_NAME}", downgrade))
        == checks
    )
    # The checks go before household_id is required again, and the columns
    # after, since the checks name them.
    assert downgrade.index("op.drop_constraint(") < downgrade.index("op.alter_column(")
    assert downgrade.index("op.alter_column(") < downgrade.index("op.drop_column(")
    for body in (upgrade, downgrade):
        assert "op.execute(" not in body
        assert "op.bulk_insert(" not in body
