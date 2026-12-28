"""Simulation output files in the workers' layout, and a stand-in for their bucket.

The workers write one Parquet file for each simulation run, with every entity's
table stacked in it (``policyengine-simulation-output-files``). The library
holds the layout and its decoder but no writer, so ``output_file_bytes`` writes
small files here.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from io import BytesIO
from typing import TYPE_CHECKING
from uuid import uuid4

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from policyengine_simulation_output_files import SIMULATION_PARQUET_PAYLOAD_CONTRACT

from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputFile,
    SimulationOutputGoneError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from uuid import UUID

LAYOUT = SIMULATION_PARQUET_PAYLOAD_CONTRACT
BUCKET = "gs://simulation-outputs"


def output_file_bytes(
    tables: Mapping[str, pd.DataFrame],
    *,
    schema_version: int = LAYOUT.payload_schema_version,
) -> bytes:
    """Return the entities' tables as one output file of ``schema_version``."""
    stacked = pd.concat(
        [
            table.assign(
                **{
                    LAYOUT.entity_column: entity,
                    LAYOUT.row_order_column: range(len(table)),
                }
            )
            for entity, table in sorted(tables.items())
        ],
        ignore_index=True,
        sort=False,
    )
    arrow_table = pa.Table.from_pandas(stacked, preserve_index=False)
    dtypes = {
        entity: {column: str(dtype) for column, dtype in table.dtypes.items()}
        for entity, table in tables.items()
    }
    metadata = {
        **(arrow_table.schema.metadata or {}),
        LAYOUT.schema_version_metadata_key.encode(): str(schema_version).encode(),
        LAYOUT.dtype_metadata_key.encode(): json.dumps(dtypes).encode(),
    }
    buffer = BytesIO()
    pq.write_table(
        arrow_table.replace_schema_metadata(metadata),
        buffer,
        compression=LAYOUT.compression,
        version=LAYOUT.parquet_version,
        data_page_version=LAYOUT.data_page_version,
    )
    return buffer.getvalue()


@dataclass
class FakeBucket:
    """The output files by their address, and each address downloaded, in order."""

    files: dict[str, bytes] = field(default_factory=dict)
    downloads: list[str] = field(default_factory=list)

    def store(
        self, contents: bytes, *, simulation_run_id: UUID | None = None
    ) -> SimulationOutputFile:
        """Keep a simulation run's file where the workers do; return its record."""
        run_id = uuid4() if simulation_run_id is None else simulation_run_id
        sha256 = hashlib.sha256(contents).hexdigest()
        output_uri = (
            f"{BUCKET}/simulation-runs/staging/us/{run_id}/output-{sha256}.parquet"
        )
        self.files[output_uri] = contents
        return SimulationOutputFile(
            simulation_run_id=run_id, output_uri=output_uri, output_sha256=sha256
        )

    def download(self, output_uri: str) -> bytes:
        """Return the file, or raise SimulationOutputGoneError as the real one does."""
        self.downloads.append(output_uri)
        if output_uri not in self.files:
            msg = "The simulation output file no longer exists"
            raise SimulationOutputGoneError(msg)
        return self.files[output_uri]


def household_table(**changes: object) -> pd.DataFrame:
    """Return one side's household table: six households of the national dataset.

    They were calculated in two groups of states, the odd and the even
    ``household_id``s, so ``household_income_decile`` holds tenths ranked
    inside each group. The third household has a negative net income, and the
    fourth a weight of 0.
    """
    columns: dict[str, object] = {
        "household_id": [1, 2, 3, 4, 5, 6],
        "household_weight": pd.Series(
            [1200.3, 800.7, 150.1, 0.0, 2000.9, 950.2], dtype="float32"
        ),
        "household_count_people": [1, 3, 2, 4, 2, 5],
        "congressional_district_geoid": [601, 601, 4804, 4804, 3601, 200],
        "household_income_decile": [5, 6, -1, 4, 10, 10],
        "household_net_income": pd.Series(
            [30_100.37, 88_000.1, -512.25, 41_000.9, 65_000.77, 150_000.6],
            dtype="float32",
        ),
        "household_benefits": [0.0, 10.5, 2.0, 0.0, 0.0, 1.0],
    }
    return pd.DataFrame({**columns, **changes})


def reform_household_table(**changes: object) -> pd.DataFrame:
    """Return the same six households with the reform's net incomes."""
    net_income = pd.Series(
        [31_100.62, 88_000.1, 487.75, 42_000.9, 65_100.77, 149_000.6], dtype="float32"
    )
    return household_table(**{"household_net_income": net_income, **changes})


def person_table() -> pd.DataFrame:
    """Return a person table, which a file holds beside its households."""
    return pd.DataFrame(
        {
            "person_id": [10, 20, 30],
            "household_id": [1, 2, 2],
            "age": [40, 41, 7],
        }
    )


def simulation_output(households: pd.DataFrame) -> bytes:
    """Return a simulation run's file: its households, beside a person table."""
    return output_file_bytes({"household": households, "person": person_table()})
