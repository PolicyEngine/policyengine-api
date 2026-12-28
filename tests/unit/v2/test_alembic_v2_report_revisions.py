"""Unit checks of the report revisions of the API v2 Alembic chain.

The revisions of the report, report run and saved report tables: shared
reports (94dc43079186), published reports (8c867f67f87f), published report
images (50430a2da57f), saved reports' current runs (7dcd2cd14330), report
types (24b571d7d079), team reports (52651be86d9d), who chooses a user
report's runs (915fb5a82eb3), published reports in one table
(a514e1cb44b1), published reports' picture credits (05a689b9d2c7), the
custom total tables' drop (c9a855c46350), archived user associations
(0aa7606b7d00) and whether a report's link shows its households
(c53a2057f664). As in
``test_alembic_v2_revisions``, where the chain's order is checked, these tests
read each revision file and check the operations it runs.
"""

import re
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from policyengine_api.constants import REPO
from policyengine_api.data.v2.models import V2_TABLE_NAMES
from tests.unit.v2.test_alembic_v2_revisions import (
    COMPARISON_TABLES_DROP_REVISION,
    CUSTOM_TOTAL_ENUM_TYPES,
    CUSTOM_TOTAL_TABLES,
    CUSTOM_TOTAL_TABLES_DROP_REVISION,
    HOUSEHOLD_RUN_TABLES_REVISION,
    INLINE_HOUSEHOLD_JOBS_REVISION,
    LOGICAL_PARAMETER_COUNT_REVISION,
    PARAMETER_PERIOD_REVISION,
    PARAMETER_VALUES_DYNAMIC_ID_DROP_REVISION,
    PUBLISHED_REPORT_IMAGE_CREDITS_REVISION,
    PUBLISHED_REPORT_IMAGES_REVISION,
    PUBLISHED_REPORTS_ONE_TABLE_REVISION,
    PUBLISHED_REPORTS_REVISION,
    REPORT_TYPES_REVISION,
    SAVED_REPORT_CURRENT_RUNS_REVISION,
    SHARED_REPORTS_REVISION,
    SHOW_HOUSEHOLDS_REVISION,
    TEAM_REPORTS_REVISION,
    USER_ASSOCIATION_ARCHIVE_REVISION,
    USER_REPORT_RUN_CHOICE_REVISION,
    USER_REPORT_USER_HOUSEHOLDS_REVISION,
    WITHHELD_AREA_CODES_REVISION,
)


def test_shared_reports_revision_is_generated_with_one_documented_correction() -> None:
    """The shared reports revision lets identical requests share reports and runs.

    It is generated on the withheld area codes revision, with one correction:
    ``user_report_run_associations.trigger`` reuses the report runs'
    ``v2_report_run_trigger`` type. It creates only that table, writes no
    data, makes three per-user columns nullable (the integration shape test
    checks the direction), and its downgrade reverses what the upgrade does.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == WITHHELD_AREA_CODES_REVISION
    ]
    assert len(children) == 1
    assert children[0].revision == SHARED_REPORTS_REVISION
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert revision.count("Dialect correction:") == 1
    assert re.search(
        r"""name=["']v2_report_run_trigger["'],\s*create_type=False""", upgrade
    )
    assert re.findall(r"""op\.create_table\(\s*["'](\w+)["']""", upgrade) == [
        "user_report_run_associations"
    ]
    assert re.findall(r"""op\.drop_table\(\s*["'](\w+)["']""", downgrade) == [
        "user_report_run_associations"
    ]
    assert upgrade.count("op.add_column(") == downgrade.count("op.drop_column(") == 8
    # The per-user columns of shared rows become nullable, and back.
    for body in (upgrade, downgrade):
        assert sorted(
            re.findall(r"""op\.alter_column\(\s*["'](\w+)["'],\s*["'](\w+)["']""", body)
        ) == [
            ("budget_window_runs", "trigger"),
            ("report_runs", "trigger"),
            ("reports", "label"),
        ]
        assert "op.execute(" not in body
        assert "op.bulk_insert(" not in body
    assert "op.drop_column(" not in upgrade
    assert "op.drop_table(" not in upgrade


def test_published_reports_revision_is_generated_with_one_documented_correction() -> (
    None
):
    """The published reports revision adds published reports and their versions.

    It is generated on the parameter values dynamic_id drop, with one
    correction to the order Alembic gave: the unique constraint on
    ``user_report_associations (id, report_id)``, which the published
    reports' composite foreign key references, is created before that table
    and dropped after it. It creates only the two tables, writes no data,
    and its downgrade drops what the upgrade creates.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == PARAMETER_VALUES_DYNAMIC_ID_DROP_REVISION
    ]
    assert len(children) == 1
    assert children[0].revision == PUBLISHED_REPORTS_REVISION
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]
    unique_constraint = "uq_user_report_associations_id_report_id"

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert "One correction to the generated operations" in revision
    assert re.findall(r"""op\.create_table\(\s*["'](\w+)["']""", upgrade) == [
        "published_reports",
        "published_report_versions",
    ]
    assert re.findall(r"""op\.drop_table\(\s*["'](\w+)["']""", downgrade) == [
        "published_report_versions",
        "published_reports",
    ]
    # The constraint exists before the key that references it, and goes after.
    assert upgrade.index(unique_constraint) < upgrade.index(
        "op.create_table('published_reports'"
    )
    assert downgrade.index(unique_constraint) > downgrade.index(
        "op.drop_table('published_reports')"
    )
    assert upgrade.count("op.create_unique_constraint(") == 1
    assert downgrade.count("op.drop_constraint(") == 1
    for body in (upgrade, downgrade):
        assert "op.execute(" not in body
        assert "op.bulk_insert(" not in body
        assert "op.alter_column(" not in body
    assert "op.drop_table(" not in upgrade
    assert "op.create_table(" not in downgrade


def test_published_report_images_revision_is_generated_as_is() -> None:
    """The card images revision adds one table and nothing else.

    It is generated on the inline household jobs revision with no correction: it
    creates ``published_report_images`` with its key to ``published_reports``
    and its three checks, writes no data, and its downgrade drops the table.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == INLINE_HOUSEHOLD_JOBS_REVISION
    ]
    assert [child.revision for child in children] == [PUBLISHED_REPORT_IMAGES_REVISION]
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert "The operations are exactly as generated." in " ".join(revision.split())
    assert re.findall(r"""op\.create_table\(\s*["'](\w+)["']""", upgrade) == [
        "published_report_images"
    ]
    assert re.findall(r"""op\.drop_table\(\s*["'](\w+)["']""", downgrade) == [
        "published_report_images"
    ]
    assert "ondelete='CASCADE'" in upgrade
    assert re.findall(r"name=op\.f\('(ck_\w+)'\)", upgrade) == [
        "ck_published_report_images_sha256",
        "ck_published_report_images_media_type",
        "ck_published_report_images_size",
    ]
    for body in (upgrade, downgrade):
        for operation in (
            "op.execute(",
            "op.bulk_insert(",
            "op.alter_column(",
            "op.add_column(",
            "op.create_index(",
            "op.create_unique_constraint(",
            "op.drop_constraint(",
        ):
            assert operation not in body, operation


def test_saved_report_current_runs_revision_is_generated_as_is() -> None:
    """The current runs revision adds two keyed columns and one constraint.

    It is generated on the published report images revision, with its ID
    chosen by ``--rev-id`` and no correction: two nullable run columns on
    ``user_report_associations``, each indexed and a ``RESTRICT`` key with
    ``report_id``, two checks, and the unique ``(id, report_id)`` on
    ``report_runs`` the first key needs. It writes no data, and its downgrade
    removes exactly those.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == PUBLISHED_REPORT_IMAGES_REVISION
    ]
    assert [child.revision for child in children] == [
        SAVED_REPORT_CURRENT_RUNS_REVISION
    ]
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {SAVED_REPORT_CURRENT_RUNS_REVISION}" in revision
    )
    assert "The operations are exactly as generated." in " ".join(revision.split())
    run_columns = ["current_report_run_id", "current_budget_window_run_id"]
    assert (
        re.findall(
            r"op\.add_column\('user_report_associations', sa\.Column\('(\w+)'", upgrade
        )
        == run_columns
    )
    assert re.findall(
        r"op\.drop_column\('user_report_associations', '(\w+)'", downgrade
    ) == [
        "current_budget_window_run_id",
        "current_report_run_id",
    ]
    assert re.findall(r"op\.create_foreign_key\('(\w+)'", upgrade) == [
        "fk_user_report_associations_current_budget_window_run",
        "fk_user_report_associations_current_report_run",
    ]
    assert upgrade.count("ondelete='RESTRICT'") == 2
    assert re.findall(r"op\.create_unique_constraint\('(\w+)', '(\w+)'", upgrade) == [
        ("uq_report_runs_id_report", "report_runs")
    ]
    assert re.findall(r"op\.create_check_constraint\(op\.f\('(\w+)'\)", upgrade) == [
        "ck_user_report_associations_current_run_report",
        "ck_user_report_associations_one_current_run",
    ]
    assert len(re.findall(r"op\.drop_constraint\(", downgrade)) == 5
    for body in (upgrade, downgrade):
        for operation in (
            "op.execute(",
            "op.bulk_insert(",
            "op.alter_column(",
            "op.create_table(",
            "op.drop_table(",
        ):
            assert operation not in body, operation


def test_report_types_revision_is_generated_with_one_approved_data_step() -> None:
    """Every report names its type: ``reports.type`` becomes required, with a check.

    It is generated, with its ID chosen through ``--rev-id``, after
    ``Report.type`` became required and ``ck_reports_type`` was added. Its one
    hand-written step, the user's explicit migration decision (D1 · 8), runs
    first and sets each report's type from its ``household_id`` and
    ``budget_window_size``, since the simulation service stored a budget window
    as ``economy`` and some reports have none. The generated downgrade drops
    the check and makes the column optional again.
    """
    paths = sorted(
        (REPO / "migrations/v2/versions").glob(f"{REPORT_TYPES_REVISION}_*.py")
    )
    assert len(paths) == 1
    revision = paths[0].read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]
    parent = SAVED_REPORT_CURRENT_RUNS_REVISION

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {REPORT_TYPES_REVISION}"
    ) in revision
    assert re.search(
        rf"""down_revision: Union\[str, None\] = ["']{parent}["']""", revision
    )
    assert "D1 · 8" in revision
    assert "correction" not in revision.lower()
    assert sorted(re.findall(r"op\.\w+", upgrade)) == [
        "op.alter_column",
        "op.create_check_constraint",
        "op.execute",
        "op.f",
    ]
    assert re.search(
        r"""op\.alter_column\(\s*["']reports["'],\s*["']type["'],\s*existing_type=sa\.VARCHAR\(length=128\),\s*nullable=False\)""",
        upgrade,
    )
    assert re.search(
        r"""op\.create_check_constraint\(\s*op\.f\(["']ck_reports_type["']\),\s*["']reports["']""",
        upgrade,
    )
    # The data step runs before the generated operations that need it.
    assert upgrade.count("Approved hand-written data step") == 1
    assert upgrade.index("op.execute(") < upgrade.index("op.alter_column(")
    assert sorted(re.findall(r"op\.\w+", downgrade)) == [
        "op.alter_column",
        "op.drop_constraint",
        "op.f",
    ]
    assert re.search(
        r"""op\.alter_column\(\s*["']reports["'],\s*["']type["'],\s*existing_type=sa\.VARCHAR\(length=128\),\s*nullable=True\)""",
        downgrade,
    )
    assert "op.bulk_insert(" not in revision


def test_team_reports_revision_is_generated_as_is() -> None:
    """The team reports revision lets a user-report association have no user.

    It is generated on the household run tables revision, with its ID chosen
    by ``--rev-id`` and no correction: ``user_report_associations.user_id``
    becomes nullable, a nullable ``created_by_client_id`` is added, and a
    check requires exactly one of the two. It writes no data, and its
    downgrade removes exactly those.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == HOUSEHOLD_RUN_TABLES_REVISION
    ]
    assert [child.revision for child in children] == [TEAM_REPORTS_REVISION]
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]
    owner_check = "ck_user_report_associations_user_or_client"

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {TEAM_REPORTS_REVISION}" in revision
    )
    assert "The operations are exactly as generated." in " ".join(revision.split())
    assert re.findall(
        r"op\.add_column\('user_report_associations', "
        r"sa\.Column\('(\w+)', sa\.Text\(\), nullable=True\)\)",
        upgrade,
    ) == ["created_by_client_id"]
    assert re.findall(
        r"op\.drop_column\('user_report_associations', '(\w+)'\)", downgrade
    ) == ["created_by_client_id"]
    assert re.findall(
        r"op\.create_check_constraint\(op\.f\('(\w+)'\), "
        r"'user_report_associations', '(.+)'\)",
        upgrade,
    ) == [(owner_check, "(user_id IS NULL) <> (created_by_client_id IS NULL)")]
    assert re.findall(
        r"op\.drop_constraint\(op\.f\('(\w+)'\), 'user_report_associations', "
        r"type_='check'\)",
        downgrade,
    ) == [owner_check]
    for body, nullable in ((upgrade, "True"), (downgrade, "False")):
        assert re.findall(
            r"op\.alter_column\('(\w+)', '(\w+)',\s*existing_type=sa\.UUID\(\),"
            r"\s*nullable=(\w+)\)",
            body,
        ) == [("user_report_associations", "user_id", nullable)]
        # Three operations; op.f only marks a constraint name as final.
        assert len(re.findall(r"\bop\.(?!f\()\w+\(", body)) == 3


def test_run_choice_revision_is_generated_with_one_data_step() -> None:
    """A user-report association records who chooses its runs, and a copy's source.

    It is generated on the user-household links revision, with its ID chosen
    through ``--rev-id``. ``user_report_associations`` gains the required
    ``owner_chooses_run``, false unless set, and the optional
    ``copied_from_user_report_id``, indexed, whose key to the same table sets
    it to null when that association is deleted. Its one hand-written step,
    the user's explicit migration decision (D8 · 6), runs once the column
    exists and sets it for team reports and for authors' and admins'
    associations. The downgrade removes exactly what the upgrade adds.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == USER_REPORT_USER_HOUSEHOLDS_REVISION
    ]
    assert [child.revision for child in children] == [USER_REPORT_RUN_CHOICE_REVISION]
    assert children[0].path is not None
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]
    table = "user_report_associations"
    source_key = "fk_user_report_associations_copied_from"
    source_index = "ix_user_report_associations_copied_from_user_report_id"

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {USER_REPORT_RUN_CHOICE_REVISION}" in revision
    )
    assert "D8 · 6" in revision
    assert sorted(re.findall(r"op\.\w+", upgrade)) == [
        "op.add_column",
        "op.add_column",
        "op.create_foreign_key",
        "op.create_index",
        "op.execute",
        "op.f",
    ]
    assert re.search(
        rf"op\.add_column\('{table}', sa\.Column\('owner_chooses_run', "
        r"sa\.Boolean\(\), server_default=sa\.text\('false'\), nullable=False\)\)",
        upgrade,
    )
    assert re.search(
        rf"op\.add_column\('{table}', sa\.Column\('copied_from_user_report_id', "
        r"sa\.(?:Uuid|UUID)\(\), nullable=True\)\)",
        upgrade,
    )
    assert re.search(
        rf"op\.create_index\(op\.f\('{source_index}'\), '{table}', "
        r"\['copied_from_user_report_id'\], unique=False\)",
        upgrade,
    )
    assert re.search(
        rf"op\.create_foreign_key\('{source_key}', '{table}', '{table}', "
        r"\['copied_from_user_report_id'\], \['id'\], ondelete='SET NULL'\)",
        upgrade,
    )
    # The data step sets the column the generated operations add.
    assert upgrade.count("Approved hand-written data step") == 1
    assert upgrade.index("'owner_chooses_run'") < upgrade.index("op.execute(")
    assert sorted(re.findall(r"op\.\w+", downgrade)) == [
        "op.drop_column",
        "op.drop_column",
        "op.drop_constraint",
        "op.drop_index",
        "op.f",
    ]
    assert sorted(re.findall(rf"op\.drop_column\('{table}', '(\w+)'\)", downgrade)) == [
        "copied_from_user_report_id",
        "owner_chooses_run",
    ]
    assert re.search(
        rf"op\.drop_constraint\('{source_key}', '{table}', type_='foreignkey'\)",
        downgrade,
    )
    assert re.search(
        rf"op\.drop_index\(op\.f\('{source_index}'\), table_name='{table}'\)",
        downgrade,
    )
    assert "op.bulk_insert(" not in revision


def test_one_table_revision_is_generated_with_one_hand_written_check() -> None:
    """Published reports move into one table, and no stored page is lost.

    It is generated on the comparison tables' drop, with its ID chosen
    through ``--rev-id``. ``published_reports``
    gains nine columns with their keys, indexes and checks, and
    ``published_report_versions`` and ``published_report_images`` are
    dropped. Its one hand-written step, Anthony's approved migration decision
    (E9 · 1), comes first in each direction: it stops, changing nothing, while
    ``published_reports`` holds a row, because the revision moves none. Its one
    correction restores the outer parentheses of the versions' check, which
    Alembic leaves out and PostgreSQL requires.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == COMPARISON_TABLES_DROP_REVISION
    ]
    assert [child.revision for child in children] == [
        PUBLISHED_REPORTS_ONE_TABLE_REVISION
    ]
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]
    columns = {
        "slug",
        "earlier_slugs",
        "report_run_id",
        "budget_window_run_id",
        "run_published_at",
        "earlier_runs",
        "image_media_type",
        "image_sha256",
        "image_data",
    }
    checks = {
        "ck_published_reports_one_run",
        "ck_published_reports_image_whole",
        "ck_published_reports_image_media_type",
        "ck_published_reports_image_sha256",
        "ck_published_reports_image_size",
    }
    dropped_tables = {"published_report_versions", "published_report_images"}

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate "
        f"--rev-id {PUBLISHED_REPORTS_ONE_TABLE_REVISION}" in revision
    )
    assert "E9 · 1" in revision
    for body in (upgrade, downgrade):
        # The check comes before every schema operation.
        refusal = body.index("_refuse_while_a_page_is_stored()")
        assert refusal < re.search(r"\bop\.(?!f\()\w+\(", body).start()
        assert body.count("_refuse_while_a_page_is_stored()") == 1
        for operation in ("op.execute(", "op.bulk_insert(", "op.alter_column("):
            assert operation not in body, operation
    added = re.findall(
        r"op\.add_column\('published_reports', sa\.Column\('(\w+)'", upgrade
    )
    assert len(added) == len(columns)
    assert set(added) == columns
    dropped = re.findall(r"op\.drop_column\('published_reports', '(\w+)'\)", downgrade)
    assert len(dropped) == len(columns)
    assert set(dropped) == columns
    assert set(re.findall(r"op\.drop_table\('(\w+)'\)", upgrade)) == dropped_tables
    assert set(re.findall(r"op\.create_table\('(\w+)'", downgrade)) == dropped_tables
    for check in checks:
        assert upgrade.count(check) == 1, check
        assert downgrade.count(check) == 1, check
    assert (
        "sa.CheckConstraint('(report_run_id IS NULL) <> "
        "(budget_window_run_id IS NULL)', "
        "name=op.f('ck_published_report_versions_one_run'))" in downgrade
    )
    assert "op.create_table(" not in upgrade
    assert "op.drop_table(" not in downgrade
    assert "op.drop_column(" not in upgrade
    assert "op.add_column(" not in downgrade


def test_picture_credits_revision_adds_only_its_two_columns() -> None:
    """The revision adds ``image_credit`` and ``hide_header_image`` and drops them.

    It is generated, with no correction, on the parameters' period revision.
    It writes no data: a stored page reads the new column's default, false,
    which PostgreSQL gives every row without rewriting the table.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == PARAMETER_PERIOD_REVISION
    ]
    assert len(children) == 1
    assert children[0].revision == PUBLISHED_REPORT_IMAGE_CREDITS_REVISION
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert "Post-generation correction:" not in revision
    assert re.findall(r"\bop\.\w+\(", upgrade) == ["op.add_column(", "op.add_column("]
    assert re.search(
        r"""op\.add_column\(\s*["']published_reports["'],\s*sa\.Column\("""
        r"""\s*["']image_credit["'],\s*"""
        r"sqlmodel\.sql\.sqltypes\.AutoString\(length=300\),\s*nullable=True,?\s*"
        r"\),?\s*\)",
        upgrade,
    )
    assert re.search(
        r"""op\.add_column\(\s*["']published_reports["'],\s*sa\.Column\("""
        r"""\s*["']hide_header_image["'],\s*sa\.Boolean\(\),\s*"""
        r"""server_default=sa\.text\(["']false["']\),\s*nullable=False,?\s*"""
        r"\),?\s*\)",
        upgrade,
    )
    assert re.findall(r"\bop\.\w+\(", downgrade) == [
        "op.drop_column(",
        "op.drop_column(",
    ]
    for column in ("image_credit", "hide_header_image"):
        assert re.search(
            rf"""op\.drop_column\(\s*["']published_reports["'],\s*["']{column}["'],?\s*\)""",
            downgrade,
        )


def test_custom_total_tables_drop_revision_is_generated_and_reversible() -> None:
    """The revision drops the two custom total tables, then their two types.

    It is generated and writes no data. Its downgrade creates both tables
    again, empty, and changes no other table.
    """
    assert CUSTOM_TOTAL_TABLES.isdisjoint(V2_TABLE_NAMES)
    paths = list(
        (REPO / "migrations/v2/versions").glob(
            f"{CUSTOM_TOTAL_TABLES_DROP_REVISION}_*.py"
        )
    )
    assert len(paths) == 1
    revision = paths[0].read_text(encoding="utf-8")
    upgrade, downgrade = revision[revision.index("def upgrade()") :].split(
        "def downgrade()"
    )

    assert (
        f"down_revision: Union[str, None] = '{LOGICAL_PARAMETER_COUNT_REVISION}'"
        in revision
    )
    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert set(re.findall(r"\bop\.\w+\(", upgrade)) == {
        "op.drop_index(",
        "op.drop_table(",
        "op.f(",
        "op.get_bind(",
    }
    table_drops = re.findall(r"op\.drop_table\('(\w+)'\)", upgrade)
    assert sorted(table_drops) == sorted(CUSTOM_TOTAL_TABLES)
    type_drops = re.findall(
        r"sa\.Enum\(name='(\w+)'\)\.drop\(op\.get_bind\(\)\)",
        upgrade[upgrade.rindex("op.drop_table(") :],
    )
    assert sorted(type_drops) == sorted(CUSTOM_TOTAL_ENUM_TYPES)
    assert upgrade.count("op.get_bind(") == len(type_drops)
    assert set(re.findall(r"\bop\.\w+\(", downgrade)) == {
        "op.create_index(",
        "op.create_table(",
        "op.f(",
    }
    table_creations = re.findall(r"op\.create_table\('(\w+)'", downgrade)
    assert sorted(table_creations) == sorted(CUSTOM_TOTAL_TABLES)


# The four tables whose rows are a person's own associations, which the
# archived user associations revision gives ``archived``.
ARCHIVED_ASSOCIATION_TABLES = (
    "user_report_associations",
    "user_policies",
    "user_household_associations",
    "user_dynamics",
)


def test_user_association_archive_revision_is_generated_as_is() -> None:
    """The revision adds ``archived`` to the four association tables and drops it.

    It is generated, with no correction, on the custom total tables' drop.
    It writes no data: every stored association reads the column's default,
    false, which PostgreSQL gives every row without rewriting the table.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == CUSTOM_TOTAL_TABLES_DROP_REVISION
    ]
    assert len(children) == 1
    assert children[0].revision == USER_ASSOCIATION_ARCHIVE_REVISION
    assert Path(children[0].path).name == (
        f"{USER_ASSOCIATION_ARCHIVE_REVISION}_record_whether_users_archived_their_.py"
    )
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert "Post-generation correction:" not in revision
    assert "op.execute(" not in revision
    assert re.findall(r"\bop\.\w+\(", upgrade) == ["op.add_column("] * 4
    assert re.findall(r"\bop\.\w+\(", downgrade) == ["op.drop_column("] * 4
    for table in ARCHIVED_ASSOCIATION_TABLES:
        assert re.search(
            rf"""op\.add_column\(\s*["']{table}["'],\s*sa\.Column\("""
            r"""\s*["']archived["'],\s*sa\.Boolean\(\),\s*"""
            r"""server_default=sa\.text\(["']false["']\),\s*nullable=False,?\s*"""
            r"\),?\s*\)",
            upgrade,
        ), table
        assert re.search(
            rf"""op\.drop_column\(\s*["']{table}["'],\s*["']archived["'],?\s*\)""",
            downgrade,
        ), table


def test_the_show_households_revision_is_generated_as_is() -> None:
    """The revision adds ``user_report_associations.show_households`` and drops it.

    It is generated, with no correction, on the archived user associations
    revision. It writes no data: every stored association reads the column's
    default, false, which PostgreSQL gives every row without rewriting the
    table.
    """
    script = ScriptDirectory.from_config(Config(str(REPO / "alembic-v2.ini")))
    children = [
        revision
        for revision in script.walk_revisions()
        if revision.down_revision == USER_ASSOCIATION_ARCHIVE_REVISION
    ]
    assert [child.revision for child in children] == [SHOW_HOUSEHOLDS_REVISION]
    revision = Path(children[0].path).read_text(encoding="utf-8")
    upgrade = revision[
        revision.index("def upgrade()") : revision.index("def downgrade()")
    ]
    downgrade = revision[revision.index("def downgrade()") :]

    assert (
        "Generation: uv run alembic -c alembic-v2.ini revision --autogenerate"
        in revision
    )
    assert "Post-generation correction:" not in revision
    assert re.findall(r"\bop\.\w+\(", upgrade) == ["op.add_column("]
    assert re.search(
        r"""op\.add_column\(\s*["']user_report_associations["'],\s*sa\.Column\("""
        r"""\s*["']show_households["'],\s*sa\.Boolean\(\),\s*"""
        r"""server_default=sa\.text\(["']false["']\),\s*nullable=False,?\s*"""
        r"\),?\s*\)",
        upgrade,
    )
    assert re.findall(r"\bop\.\w+\(", downgrade) == ["op.drop_column("]
    assert re.search(
        r"""op\.drop_column\(\s*["']user_report_associations["'],"""
        r"""\s*["']show_households["'],?\s*\)""",
        downgrade,
    )
