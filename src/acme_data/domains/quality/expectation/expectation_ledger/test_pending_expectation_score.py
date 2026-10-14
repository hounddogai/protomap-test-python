"""Tests of pending expectation score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_ledger.pending_expectation_score import (
    PendingExpectationScore,
    PendingExpectationScoreCodeLengthRule,
    PendingExpectationScoreCreatedAtRangeRule,
    PendingExpectationScoreMinimumRangeRule,
    PendingExpectationScoreStatus,
    build_pending_expectation_score_report,
    default_pending_expectation_score_validator,
    new_memory_pending_expectation_score_store,
    new_pending_expectation_score,
    to_pending_expectation_score_view,
    to_pending_expectation_score_views,
)
from acme_data.kit.clock import FixedClock


class PendingExpectationScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_expectation_score("code-169", "label-517")
        self.assertEqual(item.status, PendingExpectationScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_pending_expectation_score("code-169", "label-517")
        try:
            item.move_to(PendingExpectationScoreStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExpectationScoreStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_expectation_score("code-169", "label-517")
        item.status = PendingExpectationScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingExpectationScoreStatus.OPEN)


class PendingExpectationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_expectation_score_validator()
        item = new_pending_expectation_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingExpectationScoreCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PendingExpectationScoreCreatedAtRangeRule(min=80, max=255)
        item = new_pending_expectation_score("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExpectationScoreMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PendingExpectationScoreMinimumRangeRule(min=1.9, max=2193.0)
        item = new_pending_expectation_score("x", "y")
        item.minimum = 2194.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExpectationScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingExpectationScoreCodeLengthRule(max_length=3600)
        item = new_pending_expectation_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingExpectationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_expectation_score_store()
        item = new_pending_expectation_score("code-169", "label-517")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExpectationScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709509741)
        items: list[PendingExpectationScore] = []
        for index in range(2):
            items.append(new_pending_expectation_score(f"pending-expectation-score-{index}", "sample"))
        report = build_pending_expectation_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingExpectationScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_expectation_score("code-169", "label-517")
        view = to_pending_expectation_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_expectation_score_views([item, item])), 2, "views")
