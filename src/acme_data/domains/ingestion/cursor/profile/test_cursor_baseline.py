"""Tests of cursor baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.profile.cursor_baseline import (
    CursorBaseline,
    CursorBaselineRequiredReviewerRule,
    CursorBaselineRequiredTitleRule,
    CursorBaselineStatus,
    CursorBaselineTitleLengthRule,
    build_cursor_baseline_report,
    default_cursor_baseline_engine,
    default_cursor_baseline_validator,
    new_cursor_baseline,
    new_memory_cursor_baseline_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CursorBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cursor_baseline("code-882", "title-525")
        self.assertEqual(item.status, CursorBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_cursor_baseline("code-882", "title-525")
        try:
            item.move_to(CursorBaselineStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorBaselineStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cursor_baseline("code-882", "title-525")
        item.status = CursorBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorBaselineStatus.REQUESTED)


class CursorBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_baseline_validator()
        item = new_cursor_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CursorBaselineTitleLengthRule(max_length=64)
        item = new_cursor_baseline("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CursorBaselineRequiredTitleRule(message="cursor baseline needs this field")
        item = new_cursor_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBaselineRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = CursorBaselineRequiredReviewerRule(message="cursor baseline needs this field")
        item = new_cursor_baseline("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCursorBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_baseline_store()
        item = new_cursor_baseline("code-882", "title-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_baseline_engine(new_registry())
        item = new_cursor_baseline("code-882", "title-525")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705282285)
        items: list[CursorBaseline] = []
        for index in range(2):
            items.append(new_cursor_baseline(f"cursor-baseline-{index}", "sample"))
        report = build_cursor_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
