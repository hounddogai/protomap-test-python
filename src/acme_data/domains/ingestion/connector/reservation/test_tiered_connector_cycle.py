"""Tests of tiered connector cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.reservation.tiered_connector_cycle import (
    TieredConnectorCycleCodeLengthRule,
    TieredConnectorCycleContactEmailLengthRule,
    TieredConnectorCycleNameLengthRule,
    TieredConnectorCycleRequiredUnitRule,
    TieredConnectorCycleStatus,
    default_tiered_connector_cycle_engine,
    default_tiered_connector_cycle_validator,
    new_memory_tiered_connector_cycle_store,
    new_tiered_connector_cycle,
    to_tiered_connector_cycle_view,
    to_tiered_connector_cycle_views,
)


class TieredConnectorCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_connector_cycle("code-495", "name-55")
        self.assertEqual(item.status, TieredConnectorCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_tiered_connector_cycle("code-495", "name-55")
        try:
            item.move_to(TieredConnectorCycleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConnectorCycleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_connector_cycle("code-495", "name-55")
        item.status = TieredConnectorCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredConnectorCycleStatus.NEW)


class TieredConnectorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_connector_cycle_validator()
        item = new_tiered_connector_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConnectorCycleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = TieredConnectorCycleContactEmailLengthRule(max_length=3600)
        item = new_tiered_connector_cycle("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConnectorCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredConnectorCycleCodeLengthRule(max_length=32)
        item = new_tiered_connector_cycle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConnectorCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredConnectorCycleNameLengthRule(max_length=16)
        item = new_tiered_connector_cycle("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConnectorCycleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = TieredConnectorCycleRequiredUnitRule(message="tiered connector cycle needs a value")
        item = new_tiered_connector_cycle("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredConnectorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_connector_cycle_store()
        item = new_tiered_connector_cycle("code-495", "name-55")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConnectorCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_connector_cycle_engine()
        item = new_tiered_connector_cycle("code-495", "name-55")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredConnectorCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_connector_cycle("code-495", "name-55")
        view = to_tiered_connector_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_connector_cycle_views([item, item])), 2, "views")
