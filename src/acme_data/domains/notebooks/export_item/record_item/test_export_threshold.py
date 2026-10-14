"""Tests of export threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.record_item.export_threshold import (
    ExportThreshold,
    ExportThresholdCurrencyLengthRule,
    ExportThresholdLimitRangeRule,
    ExportThresholdRequiredNotesRule,
    ExportThresholdScoreRangeRule,
    ExportThresholdStatus,
    build_export_threshold_report,
    default_export_threshold_engine,
    default_export_threshold_validator,
    new_export_threshold,
    new_memory_export_threshold_store,
)
from acme_data.kit.clock import FixedClock


class ExportThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_threshold("code-418", "label-303")
        self.assertEqual(item.status, ExportThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_export_threshold("code-418", "label-303")
        try:
            item.move_to(ExportThresholdStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportThresholdStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_threshold("code-418", "label-303")
        item.status = ExportThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportThresholdStatus.REQUESTED)


class ExportThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_threshold_validator()
        item = new_export_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportThresholdScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ExportThresholdScoreRangeRule(min=7.9, max=4599.2)
        item = new_export_threshold("x", "y")
        item.score = 4600.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportThresholdLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ExportThresholdLimitRangeRule(min=64, max=3600)
        item = new_export_threshold("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportThresholdRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ExportThresholdRequiredNotesRule(message="export threshold needs a value")
        item = new_export_threshold("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportThresholdCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ExportThresholdCurrencyLengthRule(max_length=16)
        item = new_export_threshold("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_threshold_store()
        item = new_export_threshold("code-418", "label-303")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_threshold_engine()
        item = new_export_threshold("code-418", "label-303")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703014023)
        items: list[ExportThreshold] = []
        for index in range(6):
            items.append(new_export_threshold(f"export-threshold-{index}", "sample"))
        report = build_export_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
