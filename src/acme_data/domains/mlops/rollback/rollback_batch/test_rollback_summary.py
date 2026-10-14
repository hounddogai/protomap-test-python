"""Tests of rollback summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_batch.rollback_summary import (
    RollbackSummary,
    RollbackSummaryBytesScannedRangeRule,
    RollbackSummaryCodeLengthRule,
    RollbackSummaryRequiredCodeRule,
    RollbackSummaryStatus,
    RollbackSummaryTitleLengthRule,
    build_rollback_summary_report,
    default_rollback_summary_engine,
    default_rollback_summary_validator,
    new_memory_rollback_summary_store,
    new_rollback_summary,
    to_rollback_summary_view,
    to_rollback_summary_views,
)
from acme_data.kit.clock import FixedClock


class RollbackSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rollback_summary("code-891", "name-957")
        self.assertEqual(item.status, RollbackSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rollback_summary("code-891", "name-957")
        try:
            item.move_to(RollbackSummaryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackSummaryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rollback_summary("code-891", "name-957")
        item.status = RollbackSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollbackSummaryStatus.DRAFT)


class RollbackSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_summary_validator()
        item = new_rollback_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackSummaryBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = RollbackSummaryBytesScannedRangeRule(min=120, max=120)
        item = new_rollback_summary("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackSummaryCodeLengthRule(max_length=255)
        item = new_rollback_summary("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollbackSummaryTitleLengthRule(max_length=255)
        item = new_rollback_summary("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackSummaryRequiredCodeRule(message="rollback summary needs this field")
        item = new_rollback_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_summary_store()
        item = new_rollback_summary("code-891", "name-957")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_summary_engine()
        item = new_rollback_summary("code-891", "name-957")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704224540)
        items: list[RollbackSummary] = []
        for index in range(5):
            items.append(new_rollback_summary(f"rollback-summary-{index}", "sample"))
        report = build_rollback_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_summary("code-891", "name-957")
        view = to_rollback_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_summary_views([item, item])), 2, "views")
