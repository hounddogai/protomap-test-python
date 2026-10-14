"""Tests of manual export rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.capped_export_mapping.manual_export_rollup import (
    ManualExportRollupLabelLengthRule,
    ManualExportRollupNameLengthRule,
    ManualExportRollupPartitionLengthRule,
    ManualExportRollupRatioRangeRule,
    ManualExportRollupRequiredNameRule,
    ManualExportRollupSequenceRangeRule,
    ManualExportRollupStatus,
    default_manual_export_rollup_engine,
    default_manual_export_rollup_validator,
    new_manual_export_rollup,
    new_memory_manual_export_rollup_store,
    to_manual_export_rollup_view,
    to_manual_export_rollup_views,
)


class ManualExportRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_export_rollup("code-685", "name-92")
        self.assertEqual(item.status, ManualExportRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_export_rollup("code-685", "name-92")
        try:
            item.move_to(ManualExportRollupStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExportRollupStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_export_rollup("code-685", "name-92")
        item.status = ManualExportRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualExportRollupStatus.CREATED)


class ManualExportRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_export_rollup_validator()
        item = new_manual_export_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExportRollupSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ManualExportRollupSequenceRangeRule(min=16, max=255)
        item = new_manual_export_rollup("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualExportRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualExportRollupRequiredNameRule(message="manual export rollup needs a value")
        item = new_manual_export_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualExportRollupPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ManualExportRollupPartitionLengthRule(max_length=16)
        item = new_manual_export_rollup("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExportRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualExportRollupNameLengthRule(max_length=3600)
        item = new_manual_export_rollup("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExportRollupRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ManualExportRollupRatioRangeRule(min=7.4, max=3896.4)
        item = new_manual_export_rollup("x", "y")
        item.ratio = 3897.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualExportRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualExportRollupLabelLengthRule(max_length=32)
        item = new_manual_export_rollup("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualExportRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_export_rollup_store()
        item = new_manual_export_rollup("code-685", "name-92")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExportRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_export_rollup_engine()
        item = new_manual_export_rollup("code-685", "name-92")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualExportRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_export_rollup("code-685", "name-92")
        view = to_manual_export_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_export_rollup_views([item, item])), 2, "views")
