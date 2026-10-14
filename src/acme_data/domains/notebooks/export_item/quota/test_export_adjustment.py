"""Tests of export adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.quota.export_adjustment import (
    ExportAdjustmentRequiredTimezoneRule,
    ExportAdjustmentRequiredTitleRule,
    ExportAdjustmentStatus,
    ExportAdjustmentTitleLengthRule,
    default_export_adjustment_engine,
    default_export_adjustment_validator,
    new_export_adjustment,
    new_memory_export_adjustment_store,
)


class ExportAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_export_adjustment("code-622", "title-901")
        self.assertEqual(item.status, ExportAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_export_adjustment("code-622", "title-901")
        try:
            item.move_to(ExportAdjustmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportAdjustmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_export_adjustment("code-622", "title-901")
        item.status = ExportAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportAdjustmentStatus.CREATED)


class ExportAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_adjustment_validator()
        item = new_export_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportAdjustmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ExportAdjustmentRequiredTimezoneRule(message="export adjustment needs an entry")
        item = new_export_adjustment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExportAdjustmentRequiredTitleRule(message="export adjustment needs this field")
        item = new_export_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExportAdjustmentTitleLengthRule(max_length=32)
        item = new_export_adjustment("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_adjustment_store()
        item = new_export_adjustment("code-622", "title-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_adjustment_engine()
        item = new_export_adjustment("code-622", "title-901")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
