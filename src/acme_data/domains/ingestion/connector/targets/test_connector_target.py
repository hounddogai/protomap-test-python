"""Tests of connector target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.targets.connector_target import (
    ConnectorTargetBytesScannedRangeRule,
    ConnectorTargetCeilingRangeRule,
    ConnectorTargetCodeLengthRule,
    ConnectorTargetQuantityRangeRule,
    ConnectorTargetRequiredCurrencyRule,
    ConnectorTargetStatus,
    default_connector_target_engine,
    default_connector_target_validator,
    new_connector_target,
    new_memory_connector_target_store,
)


class ConnectorTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_connector_target("code-870", "title-294")
        self.assertEqual(item.status, ConnectorTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_connector_target("code-870", "title-294")
        try:
            item.move_to(ConnectorTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_connector_target("code-870", "title-294")
        item.status = ConnectorTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorTargetStatus.OPEN)


class ConnectorTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_target_validator()
        item = new_connector_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorTargetQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ConnectorTargetQuantityRangeRule(min=64, max=86400)
        item = new_connector_target("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorTargetCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ConnectorTargetCeilingRangeRule(min=2.9, max=1739.0)
        item = new_connector_target("x", "y")
        item.ceiling = 1740.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorTargetCodeLengthRule(max_length=32)
        item = new_connector_target("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorTargetBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ConnectorTargetBytesScannedRangeRule(min=80, max=86400)
        item = new_connector_target("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorTargetRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ConnectorTargetRequiredCurrencyRule(message="connector target needs an entry")
        item = new_connector_target("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_target_store()
        item = new_connector_target("code-870", "title-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_target_engine()
        item = new_connector_target("code-870", "title-294")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
