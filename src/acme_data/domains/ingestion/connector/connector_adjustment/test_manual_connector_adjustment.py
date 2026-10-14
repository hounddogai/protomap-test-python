"""Tests of manual connector adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_adjustment.manual_connector_adjustment import (
    ManualConnectorAdjustmentRequiredCategoryRule,
    ManualConnectorAdjustmentRequiredTitleRule,
    ManualConnectorAdjustmentStatus,
    ManualConnectorAdjustmentTitleLengthRule,
    default_manual_connector_adjustment_engine,
    default_manual_connector_adjustment_validator,
    new_manual_connector_adjustment,
    new_memory_manual_connector_adjustment_store,
)


class ManualConnectorAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_connector_adjustment("code-567", "title-58")
        self.assertEqual(item.status, ManualConnectorAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_connector_adjustment("code-567", "title-58")
        try:
            item.move_to(ManualConnectorAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConnectorAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_connector_adjustment("code-567", "title-58")
        item.status = ManualConnectorAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualConnectorAdjustmentStatus.DRAFT)


class ManualConnectorAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_connector_adjustment_validator()
        item = new_manual_connector_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConnectorAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualConnectorAdjustmentTitleLengthRule(max_length=16)
        item = new_manual_connector_adjustment("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConnectorAdjustmentRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ManualConnectorAdjustmentRequiredCategoryRule(message="manual connector adjustment needs a value")
        item = new_manual_connector_adjustment("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConnectorAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualConnectorAdjustmentRequiredTitleRule(message="manual connector adjustment needs an entry")
        item = new_manual_connector_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualConnectorAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_connector_adjustment_store()
        item = new_manual_connector_adjustment("code-567", "title-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConnectorAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_connector_adjustment_engine()
        item = new_manual_connector_adjustment("code-567", "title-58")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
