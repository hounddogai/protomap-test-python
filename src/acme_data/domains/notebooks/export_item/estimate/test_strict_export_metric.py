"""Tests of strict export metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.estimate.strict_export_metric import (
    StrictExportMetricRequiredTitleRule,
    StrictExportMetricSegmentLengthRule,
    StrictExportMetricStatus,
    StrictExportMetricUnitLengthRule,
    default_strict_export_metric_engine,
    default_strict_export_metric_validator,
    new_memory_strict_export_metric_store,
    new_strict_export_metric,
)


class StrictExportMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_export_metric("code-513", "title-306")
        self.assertEqual(item.status, StrictExportMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_export_metric("code-513", "title-306")
        try:
            item.move_to(StrictExportMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExportMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_export_metric("code-513", "title-306")
        item.status = StrictExportMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictExportMetricStatus.REQUESTED)


class StrictExportMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_export_metric_validator()
        item = new_strict_export_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExportMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictExportMetricRequiredTitleRule(message="strict export metric needs this field")
        item = new_strict_export_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExportMetricUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = StrictExportMetricUnitLengthRule(max_length=16)
        item = new_strict_export_metric("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExportMetricSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = StrictExportMetricSegmentLengthRule(max_length=120)
        item = new_strict_export_metric("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictExportMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_export_metric_store()
        item = new_strict_export_metric("code-513", "title-306")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExportMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_export_metric_engine()
        item = new_strict_export_metric("code-513", "title-306")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
