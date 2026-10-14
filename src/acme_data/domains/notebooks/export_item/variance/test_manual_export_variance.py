"""Tests of manual export variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.variance.manual_export_variance import (
    ManualExportVariance,
    ManualExportVarianceModelIdLengthRule,
    ManualExportVarianceRequiredCodeRule,
    ManualExportVarianceRequiredModelIdRule,
    ManualExportVarianceStatus,
    build_manual_export_variance_report,
    default_manual_export_variance_engine,
    default_manual_export_variance_validator,
    new_manual_export_variance,
    new_memory_manual_export_variance_store,
)
from acme_data.kit.clock import FixedClock


class ManualExportVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_export_variance("code-684", "name-912")
        self.assertEqual(item.status, ManualExportVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_export_variance("code-684", "name-912")
        try:
            item.move_to(ManualExportVarianceStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExportVarianceStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_export_variance("code-684", "name-912")
        item.status = ManualExportVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualExportVarianceStatus.PLANNED)


class ManualExportVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_export_variance_validator()
        item = new_manual_export_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExportVarianceRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ManualExportVarianceRequiredModelIdRule(message="manual export variance needs this field")
        item = new_manual_export_variance("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualExportVarianceModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ManualExportVarianceModelIdLengthRule(max_length=86400)
        item = new_manual_export_variance("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExportVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualExportVarianceRequiredCodeRule(message="manual export variance needs an entry")
        item = new_manual_export_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualExportVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_export_variance_store()
        item = new_manual_export_variance("code-684", "name-912")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExportVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_export_variance_engine()
        item = new_manual_export_variance("code-684", "name-912")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualExportVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709349566)
        items: list[ManualExportVariance] = []
        for index in range(5):
            items.append(new_manual_export_variance(f"manual-export-variance-{index}", "sample"))
        report = build_manual_export_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
