import importlib.metadata
import json
import subprocess
import sys

import pytest
from packaging.version import Version

from policyengine_api.constants import (
    COUNTRY_PACKAGE_VERSIONS,
    POLICYENGINE_CORE_VERSION,
    POLICYENGINE_VERSION,
    REGION_PREFIXES,
    RUNTIME_CACHE_SCHEMA_VERSIONS,
    RUNTIME_CACHE_VERSION_LENGTH,
    UK_REGION_TYPES,
    US_REGION_TYPES,
    _bundle_dataset_display_label,
    _load_policyengine_bundle,
    _normalize_distribution_name,
    _resolve_distribution_version,
    get_economy_impact_cache_version,
    get_py_manifest,
    get_report_output_cache_version,
)

# Prepended to a subprocess script: any import of .py (the ``policyengine``
# package) after this raises.
BLOCK_POLICYENGINE_IMPORTS = """
import importlib.abc
import json
import sys


class BlockPolicyEngineImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "policyengine" or fullname.startswith("policyengine."):
            raise AssertionError(f"Unexpected import: {fullname}")
        return None


sys.meta_path.insert(0, BlockPolicyEngineImports())
"""

# The first .py release whose inequality outputs (the Gini coefficient and
# the top 10%, top 1% and bottom 50% income shares) rank households with equal
# incomes in the order of their rows (PolicyEngine/policyengine.py#777).
FIRST_RELEASE_WITH_STABLE_INEQUALITY_SORT = Version("6.20.4")

# The first .py release whose US simulations built from a dataset list every
# stored dataset column in ``input_variables``, so policyengine-us's
# ``marginal_tax_rate`` recalculates net income with the household's inputs
# (PolicyEngine/policyengine.py#783).
FIRST_RELEASE_RECORDING_DATASET_INPUTS = Version("6.20.5")

# The first policyengine-core release that does less work per calculation:
# from 3.37.0 a microsimulation builds no weights for core's own reads, and
# from 3.37.2 a parameter node at an instant resolves each child when it is
# first read, instead of building the whole parameter tree for every instant.
FIRST_CORE_RELEASE_RESOLVING_PARAMETERS_ON_FIRST_READ = Version("3.37.2")

# The first policyengine-us release in the 2.2 release series, the one .py's
# certified US data supports, that builds a reform's tax-benefit system from
# the already built default system instead of reloading every parameter and
# variable file (PolicyEngine/policyengine-us#12062, backported from
# PolicyEngine/policyengine-us#11129).
FIRST_US_RELEASE_DERIVING_REFORM_SYSTEMS = Version("2.2.3")


class TestBundleDatasetDisplayLabels:
    @pytest.mark.parametrize(
        ("dataset_name", "expected_label"),
        [
            ("populace_us_2024", "Microcosm"),
            ("microcosm_uk_2024_25", "Microcosm"),
            ("microcosm_uk_2024_25_dense", "Microcosm"),
            ("enhanced_frs_2024_25", "Enhanced FRS"),
            ("future_dataset", "Certified dataset"),
            (None, "Certified dataset"),
        ],
    )
    def test__uses_user_facing_dataset_family_name(self, dataset_name, expected_label):
        assert _bundle_dataset_display_label(dataset_name) == expected_label


class TestUKRegionTypes:
    """Tests for UK_REGION_TYPES constant."""

    def test__contains_national(self):
        assert "national" in UK_REGION_TYPES

    def test__contains_country(self):
        assert "country" in UK_REGION_TYPES

    def test__contains_constituency(self):
        assert "constituency" in UK_REGION_TYPES

    def test__contains_local_authority(self):
        assert "local_authority" in UK_REGION_TYPES

    def test__has_exactly_four_types(self):
        assert len(UK_REGION_TYPES) == 4


class TestUSRegionTypes:
    """Tests for US_REGION_TYPES constant."""

    def test__contains_national(self):
        assert "national" in US_REGION_TYPES

    def test__contains_state(self):
        assert "state" in US_REGION_TYPES

    def test__contains_place(self):
        assert "place" in US_REGION_TYPES

    def test__contains_congressional_district(self):
        assert "congressional_district" in US_REGION_TYPES

    def test__has_exactly_four_types(self):
        assert len(US_REGION_TYPES) == 4


class TestRegionPrefixes:
    """Tests for REGION_PREFIXES constant."""

    class TestUKPrefixes:
        """Tests for UK region prefixes."""

        def test__uk_key_exists(self):
            assert "uk" in REGION_PREFIXES

        def test__contains_country_prefix(self):
            assert "country/" in REGION_PREFIXES["uk"]

        def test__contains_constituency_prefix(self):
            assert "constituency/" in REGION_PREFIXES["uk"]

        def test__contains_local_authority_prefix(self):
            assert "local_authority/" in REGION_PREFIXES["uk"]

        def test__has_exactly_three_prefixes(self):
            assert len(REGION_PREFIXES["uk"]) == 3

    class TestUSPrefixes:
        """Tests for US region prefixes."""

        def test__us_key_exists(self):
            assert "us" in REGION_PREFIXES

        def test__contains_state_prefix(self):
            assert "state/" in REGION_PREFIXES["us"]

        def test__contains_place_prefix(self):
            assert "place/" in REGION_PREFIXES["us"]

        def test__contains_congressional_district_prefix(self):
            assert "congressional_district/" in REGION_PREFIXES["us"]

        def test__has_exactly_three_prefixes(self):
            assert len(REGION_PREFIXES["us"]) == 3


class TestEconomyImpactCacheVersion:
    # Since its move to .py 4.x, the simulation API returned decile.relative
    # and the UK wealth_decile.relative as percentages (x100) instead of
    # fractions (PolicyEngine/policyengine-sim-api#827). Economy results
    # cached under schema version 3 can hold those values, and the cache key
    # does not change when the simulation API's code does, so version 4 makes
    # every economy cache lookup miss them and recompute. Version 5 does the
    # same for UK results whose budget headline leaves out employer National
    # Insurance (PolicyEngine/policyengine-sim-api#1170).
    def test__economy_impact_schema_version_is_5(self):
        assert RUNTIME_CACHE_SCHEMA_VERSIONS["economy_impact"] == 5

    @pytest.mark.parametrize("country_id", ["us", "uk"])
    def test__economy_impact_cache_version_carries_schema_version_5(self, country_id):
        cache_version = get_economy_impact_cache_version(country_id)

        assert cache_version.startswith("e5")
        assert len(cache_version) == RUNTIME_CACHE_VERSION_LENGTH


class TestReportOutputCacheVersion:
    # A report output is saved with the result the app computed, and is not read
    # back from the economy cache, so a UK report saved with a budget headline
    # that leaves out employer National Insurance
    # (PolicyEngine/policyengine-sim-api#1170) keeps it until its own version
    # changes.
    def test__report_output_schema_version_is_4(self):
        assert RUNTIME_CACHE_SCHEMA_VERSIONS["report_output"] == 4

    @pytest.mark.parametrize("country_id", ["us", "uk"])
    def test__report_output_cache_version_carries_schema_version_4(self, country_id):
        cache_version = get_report_output_cache_version(country_id)

        assert cache_version.startswith("r4")
        assert len(cache_version) == RUNTIME_CACHE_VERSION_LENGTH


class TestDistributionVersionHelpers:
    def test__normalize_distribution_name(self):
        assert _normalize_distribution_name("policyengine_core") == (
            "policyengine-core"
        )
        assert _normalize_distribution_name("PolicyEngine-Core") == (
            "policyengine-core"
        )

    def test__resolve_distribution_version_prefers_first_available_name(self):
        dist_versions = {
            "policyengine-core": "3.23.6",
            "policyengine": "0.12.1",
        }

        assert (
            _resolve_distribution_version(
                dist_versions, "policyengine-core", "policyengine"
            )
            == "3.23.6"
        )

    def test__resolve_distribution_version_falls_back_to_default(self):
        assert (
            _resolve_distribution_version({}, "policyengine-core", "policyengine")
            == "0.0.0"
        )


class TestPolicyEngineBundleVersions:
    @staticmethod
    def _expected_bundle_versions() -> dict[str, str]:
        manifest = json.loads(get_py_manifest().read_text(encoding="utf-8"))
        packages = manifest["packages"]
        normalized_packages = {
            _normalize_distribution_name(package.get("name") or package_key): package
            for package_key, package in packages.items()
        }
        return {
            "policyengine": str(
                manifest.get("policyengine_version") or manifest.get("bundle_version")
            ),
            "core": str(normalized_packages["policyengine-core"]["version"]),
            "us": str(normalized_packages["policyengine-us"]["version"]),
            "uk": str(normalized_packages["policyengine-uk"]["version"]),
        }

    def test__get_py_manifest_returns_packaged_manifest_path(self):
        manifest_path = get_py_manifest()

        assert manifest_path.name == "manifest.json"
        assert manifest_path.exists()

    def test__constants_load_from_manifest_without_importing_policyengine(self):
        code = (
            BLOCK_POLICYENGINE_IMPORTS
            + """
from policyengine_api.constants import (  # noqa: E402
    COUNTRY_PACKAGE_VERSIONS,
    POLICYENGINE_CORE_VERSION,
    POLICYENGINE_VERSION,
)

print(
    json.dumps(
        {
            "policyengine": POLICYENGINE_VERSION,
            "core": POLICYENGINE_CORE_VERSION,
            "us": COUNTRY_PACKAGE_VERSIONS["us"],
            "uk": COUNTRY_PACKAGE_VERSIONS["uk"],
        }
    )
)
"""
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            text=True,
            capture_output=True,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == self._expected_bundle_versions()

    def test__uk_area_lists_load_without_importing_policyengine(self):
        """.py's packaged area lists are read in file order, without importing .py.

        Importing any .py module builds .py's country models, which takes
        several seconds and requests release manifests over the network.
        """
        code = (
            BLOCK_POLICYENGINE_IMPORTS
            + """
from policyengine_api.data.uk_regions import uk_areas  # noqa: E402

print(
    json.dumps(
        {
            area_type: [area.name for area in uk_areas(area_type)]
            for area_type in ("constituency", "local_authority")
        }
    )
)
"""
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            text=True,
            capture_output=True,
            check=False,
        )

        from policyengine.countries.uk.regions import build_uk_region_registry

        registry = build_uk_region_registry(
            include_constituencies=True, include_local_authorities=True
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {
            area_type: [region.label for region in registry.get_by_type(area_type)]
            for area_type in ("constituency", "local_authority")
        }

    def test__load_policyengine_bundle_rejects_missing_manifest(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(
            "policyengine_api.constants.get_py_manifest",
            lambda: tmp_path / "missing-manifest.json",
        )

        with pytest.raises(RuntimeError, match="Could not read PolicyEngine"):
            _load_policyengine_bundle()

    def test__load_policyengine_bundle_rejects_non_object_manifest(
        self, monkeypatch, tmp_path
    ):
        manifest_path = tmp_path / "manifest.json"
        manifest_path.write_text("[]", encoding="utf-8")
        monkeypatch.setattr(
            "policyengine_api.constants.get_py_manifest",
            lambda: manifest_path,
        )

        with pytest.raises(TypeError, match="must be a JSON object"):
            _load_policyengine_bundle()

    def test__requests_name_a_release_that_sorts_incomes_stably(self):
        """API v1's reports run on a .py release with the stable inequality sort.

        Economy requests send ``POLICYENGINE_VERSION`` as
        ``policyengine_version``, and the simulation service runs each request
        on the app it deployed for that version. The /v2/ routes read the
        catalog of the installed distribution's version. Before 6.20.4, .py
        ranked households with equal incomes with numpy's default sort, whose
        order depends on the CPU, so the same report could give different top
        income shares on different hosts.
        """
        installed_version = importlib.metadata.version("policyengine")

        assert installed_version == POLICYENGINE_VERSION
        assert Version(installed_version) >= FIRST_RELEASE_WITH_STABLE_INEQUALITY_SORT

    def test__requests_name_a_release_that_records_dataset_inputs(self):
        """API v1's economy requests run on a .py release that records dataset inputs.

        Economy requests send ``POLICYENGINE_VERSION`` as
        ``policyengine_version``, and the simulation service runs each request
        on the app it deployed for that version. From 6.0.0 up to the release
        in ``FIRST_RELEASE_RECORDING_DATASET_INPUTS``, .py built a US
        simulation from a dataset without listing most of the dataset's
        columns in ``input_variables``. policyengine-us's ``marginal_tax_rate``
        raises the earnings of each of the household's two adults with the
        highest market income in a branch of the simulation that deletes every
        variable not in that list, then recalculates household net income.
        The branch lost the household's income other than earnings, its age
        and its location, so marginal tax rates were wrong, and
        ``target=cliff`` results counted the lost income as cliff gaps.
        """
        assert Version(POLICYENGINE_VERSION) >= FIRST_RELEASE_RECORDING_DATASET_INPUTS

    def test__requests_name_a_bundle_resolving_core_parameters_on_first_read(self):
        """API v1's economy requests run on a core that resolves parameters lazily.

        Economy requests send ``POLICYENGINE_VERSION`` as
        ``policyengine_version``, and the simulation service runs each request
        on the app it deployed for that version, which installs the
        policyengine-core release in that version's bundle.
        ``POLICYENGINE_CORE_VERSION`` is read from the same bundle manifest.
        """
        assert (
            Version(POLICYENGINE_CORE_VERSION)
            >= FIRST_CORE_RELEASE_RESOLVING_PARAMETERS_ON_FIRST_READ
        )

    def test__requests_name_a_bundle_deriving_us_reform_systems(self):
        """API v1's US economy requests build reform systems from the default system.

        The simulation service's app for ``POLICYENGINE_VERSION`` installs the
        policyengine-us release in that version's bundle, which
        ``COUNTRY_PACKAGE_VERSIONS["us"]`` reads from the bundle manifest.
        Before the release in ``FIRST_US_RELEASE_DERIVING_REFORM_SYSTEMS``,
        every US reform loaded all of policyengine-us's parameter and variable
        files again to build its tax-benefit system. From that release, a
        reform's system is derived from the already built default system
        whenever that system is unchanged since it was built
        (``CountryTaxBenefitSystem.can_derive_reform_systems``), and rebuilt
        otherwise.
        """
        assert (
            Version(COUNTRY_PACKAGE_VERSIONS["us"])
            >= FIRST_US_RELEASE_DERIVING_REFORM_SYSTEMS
        )

    def test__uses_policyengine_bundle_versions_for_us_uk_and_core(self):
        expected_versions = self._expected_bundle_versions()
        assert expected_versions["policyengine"] == POLICYENGINE_VERSION
        assert expected_versions["core"] == POLICYENGINE_CORE_VERSION
        assert COUNTRY_PACKAGE_VERSIONS["us"] == expected_versions["us"]
        assert COUNTRY_PACKAGE_VERSIONS["uk"] == expected_versions["uk"]
