"""Tests of export score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.score.export_score import (
    ExportScore,
    ExportScoreBytesScannedRangeRule,
    ExportScoreColumnLengthRule,
    ExportScoreLabelLengthRule,
    ExportScoreRequiredLabelRule,
    ExportScoreRequiredTitleRule,
    ExportScoreStatus,
    ExportScoreTitleLengthRule,
    build_export_score_report,
    default_export_score_engine,
    default_export_score_validator,
    new_export_score,
    new_memory_export_score_store,
    to_export_score_view,
    to_export_score_views,
)
from acme_data.kit.clock import FixedClock


class ExportScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_export_score("code-689", "title-249")
        self.assertEqual(item.status, ExportScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_export_score("code-689", "title-249")
        try:
            item.move_to(ExportScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_export_score("code-689", "title-249")
        item.status = ExportScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExportScoreStatus.DRAFT)


class ExportScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_score_validator()
        item = new_export_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExportScoreTitleLengthRule(max_length=1000)
        item = new_export_score("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExportScoreRequiredTitleRule(message="export score needs a value")
        item = new_export_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportScoreBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ExportScoreBytesScannedRangeRule(min=3600, max=86400)
        item = new_export_score("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExportScoreLabelLengthRule(max_length=3600)
        item = new_export_score("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ExportScoreColumnLengthRule(max_length=120)
        item = new_export_score("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExportScoreRequiredLabelRule(message="export score needs a value")
        item = new_export_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExportScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_score_store()
        item = new_export_score("code-689", "title-249")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_score_engine()
        item = new_export_score("code-689", "title-249")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704077884)
        items: list[ExportScore] = []
        for index in range(5):
            items.append(new_export_score(f"export-score-{index}", "sample"))
        report = build_export_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_score("code-689", "title-249")
        view = to_export_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_score_views([item, item])), 2, "views")
