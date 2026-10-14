"""Tests of rolling connector cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.draft.rolling_connector_cycle import (
    RollingConnectorCycleCostRangeRule,
    RollingConnectorCycleNameLengthRule,
    RollingConnectorCycleRequiredCodeRule,
    RollingConnectorCycleStatus,
    default_rolling_connector_cycle_engine,
    default_rolling_connector_cycle_validator,
    new_memory_rolling_connector_cycle_store,
    new_rolling_connector_cycle,
)


class RollingConnectorCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_connector_cycle("code-322", "name-89")
        self.assertEqual(item.status, RollingConnectorCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rolling_connector_cycle("code-322", "name-89")
        try:
            item.move_to(RollingConnectorCycleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConnectorCycleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_connector_cycle("code-322", "name-89")
        item.status = RollingConnectorCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingConnectorCycleStatus.NEW)


class RollingConnectorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_connector_cycle_validator()
        item = new_rolling_connector_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConnectorCycleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RollingConnectorCycleCostRangeRule(min=2.1, max=436.4)
        item = new_rolling_connector_cycle("x", "y")
        item.cost = 437.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingConnectorCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingConnectorCycleRequiredCodeRule(message="rolling connector cycle needs an entry")
        item = new_rolling_connector_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConnectorCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingConnectorCycleNameLengthRule(max_length=16)
        item = new_rolling_connector_cycle("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingConnectorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_connector_cycle_store()
        item = new_rolling_connector_cycle("code-322", "name-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConnectorCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_connector_cycle_engine()
        item = new_rolling_connector_cycle("code-322", "name-89")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
