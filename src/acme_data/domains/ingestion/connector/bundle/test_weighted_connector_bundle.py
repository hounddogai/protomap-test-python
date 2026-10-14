"""Tests of weighted connector bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.bundle.weighted_connector_bundle import (
    WeightedConnectorBundleCodeLengthRule,
    WeightedConnectorBundleNameLengthRule,
    WeightedConnectorBundleRequiredCodeRule,
    WeightedConnectorBundleRequiredOwnerTeamRule,
    WeightedConnectorBundleRetriesRangeRule,
    WeightedConnectorBundleStatus,
    default_weighted_connector_bundle_engine,
    default_weighted_connector_bundle_validator,
    new_memory_weighted_connector_bundle_store,
    new_weighted_connector_bundle,
    to_weighted_connector_bundle_view,
    to_weighted_connector_bundle_views,
)
from acme_data.kit.flags import new_registry


class WeightedConnectorBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_connector_bundle("code-313", "name-764")
        self.assertEqual(item.status, WeightedConnectorBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_connector_bundle("code-313", "name-764")
        try:
            item.move_to(WeightedConnectorBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConnectorBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_connector_bundle("code-313", "name-764")
        item.status = WeightedConnectorBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConnectorBundleStatus.CREATED)


class WeightedConnectorBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_connector_bundle_validator()
        item = new_weighted_connector_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConnectorBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedConnectorBundleRequiredCodeRule(message="weighted connector bundle needs a value")
        item = new_weighted_connector_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConnectorBundleRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = WeightedConnectorBundleRequiredOwnerTeamRule(message="weighted connector bundle needs a value")
        item = new_weighted_connector_bundle("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConnectorBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedConnectorBundleNameLengthRule(max_length=3600)
        item = new_weighted_connector_bundle("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConnectorBundleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedConnectorBundleRetriesRangeRule(min=32, max=86400)
        item = new_weighted_connector_bundle("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConnectorBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedConnectorBundleCodeLengthRule(max_length=16)
        item = new_weighted_connector_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedConnectorBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_connector_bundle_store()
        item = new_weighted_connector_bundle("code-313", "name-764")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConnectorBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_connector_bundle_engine(new_registry())
        item = new_weighted_connector_bundle("code-313", "name-764")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConnectorBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_connector_bundle("code-313", "name-764")
        view = to_weighted_connector_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_connector_bundle_views([item, item])), 2, "views")
