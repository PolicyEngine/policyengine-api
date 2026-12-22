"""Disposable-Postgres coverage: each tree folder's count of logical parameters.

Publication writes ``logical_parameter_count`` with each version's tree. It
also rewrites the tree of a catalog country's stored version that has a folder
row without a count, which a release from before the column wrote: it deletes
the version's rows and writes them again from the catalog. Other stored
versions keep their trees as they are.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import sqlalchemy as sa
from sqlmodel import col

from policyengine_api.data.v2.catalog import publication as publication_module
from policyengine_api.data.v2.catalog import (
    publication_parameter_tree as tree_publication_module,
)
from policyengine_api.data.v2.catalog.publication import (
    CatalogPublicationError,
    publish_catalog,
)
from policyengine_api.data.v2.models import (
    ParameterTreeChild,
    TaxBenefitModel,
    TaxBenefitModelVersion,
)
from policyengine_api.data.v2.privileges import CATALOG_WRITER_ROLE
from tests.fixtures.v2_catalog import normalized_catalog
from tests.integration.catalog_publication_support import (
    emptied_catalog,
    stored_identifiers,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from uuid import UUID

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.data.v2.catalog.records import NormalizedCatalog

# The fixture catalog's tree: gov holds gov.example, which holds one parameter.
FIXTURE_COUNTS = {"gov": 1, "gov.example": 1, "gov.example.rate": None}
FIXTURE_TREE_ROWS = len(FIXTURE_COUNTS)


@pytest.fixture
def publication_sessions(
    v2_owner_sessions: sessionmaker[Session],
) -> Iterator[sessionmaker[Session]]:
    with emptied_catalog(v2_owner_sessions) as sessions:
        yield sessions


def _version_ids(version: str) -> sa.Select[Any]:
    """Select the IDs of the stored versions of one .py version, for every model."""
    return sa.select(col(TaxBenefitModelVersion.id)).where(
        col(TaxBenefitModelVersion.version) == version
    )


def _tree_rows(
    sessions: sessionmaker[Session], version: str
) -> dict[str, dict[str, tuple[Any, ...]]]:
    """Return each model's stored tree rows of one .py version, by path.

    A row is its ID, its count and its other columns, in that order.
    """
    rows: dict[str, dict[str, tuple[Any, ...]]] = {}
    with sessions() as session:
        for model_name, row in session.execute(
            sa.select(col(TaxBenefitModel.name), ParameterTreeChild)
            .join(
                TaxBenefitModelVersion,
                col(TaxBenefitModelVersion.id)
                == col(ParameterTreeChild.tax_benefit_model_version_id),
            )
            .join(
                TaxBenefitModel,
                col(TaxBenefitModel.id) == col(TaxBenefitModelVersion.model_id),
            )
            .where(col(TaxBenefitModelVersion.version) == version)
        ).all():
            rows.setdefault(model_name, {})[row.path] = (
                row.id,
                row.logical_parameter_count,
                row.parent_path,
                row.position,
                row.label,
                row.child_type,
                row.child_count,
                row.reform_position,
                row.reform_child_count,
                row.parameter_id,
                row.economy,
                row.household,
            )
    return rows


def _counts(
    sessions: sessionmaker[Session], version: str
) -> dict[str, dict[str, int | None]]:
    """Return each model's stored counts of one .py version, by path."""
    return {
        model_name: {path: row[1] for path, row in rows.items()}
        for model_name, rows in _tree_rows(sessions, version).items()
    }


def _clear_counts(
    sessions: sessionmaker[Session], version: str, paths: tuple[str, ...] = ()
) -> None:
    """Make a version's stored trees look written before the counts.

    With ``paths``, clear only those rows' counts.
    """
    statement = (
        sa.update(ParameterTreeChild)
        .where(
            col(ParameterTreeChild.tax_benefit_model_version_id).in_(
                _version_ids(version)
            )
        )
        .values(logical_parameter_count=None)
    )
    if paths:
        statement = statement.where(col(ParameterTreeChild.path).in_(paths))
    with sessions.begin() as session:
        session.execute(statement)


def _written(catalog: NormalizedCatalog) -> tuple[tuple[str, str, int], ...]:
    """Return what publication reports when it writes every catalog country's tree."""
    return tuple(
        (country.model.name, country.model_version.version, FIXTURE_TREE_ROWS)
        for country in sorted(catalog.countries, key=lambda item: item.model.name)
    )


def test_publication_writes_each_folders_logical_parameter_count(
    publication_sessions: sessionmaker[Session],
) -> None:
    catalog = normalized_catalog()

    publish_catalog(publication_sessions, catalog)

    version = catalog.country("us").model_version.version
    assert _counts(publication_sessions, version) == {
        country.model.name: FIXTURE_COUNTS for country in catalog.countries
    }


@pytest.mark.parametrize(
    "cleared_paths",
    [(), ("gov.example",)],
    ids=["every row", "one folder"],
)
def test_publication_rewrites_the_installed_versions_tree_without_counts(
    publication_sessions: sessionmaker[Session],
    cleared_paths: tuple[str, ...],
) -> None:
    """A tree written before the counts is written again, with them.

    The rows are deleted and inserted again from the catalog, so each has a
    new ID and otherwise the same columns; no other catalog row changes, and
    publishing once more writes nothing.
    """
    catalog = normalized_catalog()
    version = catalog.country("us").model_version.version
    publish_catalog(publication_sessions, catalog)
    before = _tree_rows(publication_sessions, version)
    _clear_counts(publication_sessions, version, cleared_paths)
    identifiers_before = stored_identifiers(publication_sessions)

    evidence = publish_catalog(publication_sessions, catalog)
    again = publish_catalog(publication_sessions, catalog)

    assert evidence.parameter_trees_written == _written(catalog)
    assert again.parameter_trees_written == ()
    after = _tree_rows(publication_sessions, version)
    assert _counts(publication_sessions, version) == {
        country.model.name: FIXTURE_COUNTS for country in catalog.countries
    }
    for model_name, rows in before.items():
        assert {path: row[1:] for path, row in after[model_name].items()} == {
            path: row[1:] for path, row in rows.items()
        }
        assert {row[0] for row in after[model_name].values()}.isdisjoint(
            row[0] for row in rows.values()
        )
    assert stored_identifiers(publication_sessions) == identifiers_before


def test_another_stored_version_keeps_its_tree_without_counts(
    publication_sessions: sessionmaker[Session],
) -> None:
    """Only the versions publication publishes or runs get counts.

    An older stored version's tree would have to be derived from what an
    earlier release stored: a data migration of versions nothing reads.
    """
    older = normalized_catalog(policyengine_version="1.0.0")
    catalog = normalized_catalog()
    older_version = older.country("us").model_version.version
    publish_catalog(publication_sessions, older)
    _clear_counts(publication_sessions, older_version)

    evidence = publish_catalog(publication_sessions, catalog)

    assert evidence.parameter_trees_written == _written(catalog)
    assert _counts(publication_sessions, older_version) == {
        country.model.name: dict.fromkeys(FIXTURE_COUNTS) for country in older.countries
    }


def test_publication_fails_when_a_version_keeps_a_tree_without_counts(
    publication_sessions: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = normalized_catalog()
    version = catalog.country("us").model_version.version
    publish_catalog(publication_sessions, catalog)
    _clear_counts(publication_sessions, version, ("gov",))
    monkeypatch.setattr(
        publication_module,
        "write_parameter_trees",
        lambda _session, _countries: (),
    )

    with pytest.raises(
        CatalogPublicationError,
        match="has a parameter tree without logical parameter counts",
    ):
        publish_catalog(publication_sessions, catalog)

    assert {
        model_name: counts["gov"]
        for model_name, counts in _counts(publication_sessions, version).items()
    } == {country.model.name: None for country in catalog.countries}


def test_a_failed_rewrite_leaves_the_tree_it_deleted(
    publication_sessions: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Publication's transaction undoes the delete when writing the tree fails.

    Building the new tree refuses after the old one is deleted, because the
    stored version seems to lack its parameters. The delete ran and left the
    version without rows inside the transaction; the old rows, with their IDs
    and without counts, are still stored afterwards.
    """
    catalog = normalized_catalog()
    version = catalog.country("us").model_version.version
    publish_catalog(publication_sessions, catalog)
    _clear_counts(publication_sessions, version)
    before = _tree_rows(publication_sessions, version)
    delete_tree = tree_publication_module._delete_tree
    rows_left_after_delete: list[int | None] = []

    def recorded_delete(session: Session, version_id: UUID) -> None:
        delete_tree(session, version_id)
        rows_left_after_delete.append(
            session.scalar(
                sa.select(sa.func.count())
                .select_from(ParameterTreeChild)
                .where(
                    col(ParameterTreeChild.tax_benefit_model_version_id) == version_id
                )
            )
        )

    monkeypatch.setattr(tree_publication_module, "_delete_tree", recorded_delete)
    monkeypatch.setattr(
        tree_publication_module,
        "_stored_parameter_ids",
        lambda _session, _version_id: {},
    )

    with pytest.raises(CatalogPublicationError, match="lacks the parameter"):
        publish_catalog(publication_sessions, catalog)

    assert rows_left_after_delete == [0]
    assert _tree_rows(publication_sessions, version) == before


def test_the_catalog_writer_role_rewrites_a_tree_without_counts(
    publication_sessions: sessionmaker[Session],
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> None:
    """The rewrite needs only the catalog writer's INSERT and DELETE on the tree."""
    catalog = normalized_catalog()
    version = catalog.country("us").model_version.version
    publish_catalog(publication_sessions, catalog)
    _clear_counts(publication_sessions, version)

    evidence = publish_catalog(v2_sessions_as_role(CATALOG_WRITER_ROLE), catalog)

    assert evidence.parameter_trees_written == _written(catalog)
    assert _counts(publication_sessions, version) == {
        country.model.name: FIXTURE_COUNTS for country in catalog.countries
    }
