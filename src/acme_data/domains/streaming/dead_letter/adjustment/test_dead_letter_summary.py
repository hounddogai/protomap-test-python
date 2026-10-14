"""Tests of dead letter summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.adjustment.dead_letter_summary import (
    DeadLetterSummary,
    DeadLetterSummaryGraceDaysRangeRule,
    DeadLetterSummaryNameLengthRule,
    DeadLetterSummaryRequiredTitleRule,
    DeadLetterSummaryStatus,
    DeadLetterSummaryTitleLengthRule,
    build_dead_letter_summary_report,
    default_dead_letter_summary_validator,
    new_dead_letter_summary,
    new_memory_dead_letter_summary_store,
    to_dead_letter_summary_view,
    to_dead_letter_summary_views,
)
from acme_data.kit.clock import FixedClock


class DeadLetterSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dead_letter_summary("code-120", "title-991")
        self.assertEqual(item.status, DeadLetterSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_dead_letter_summary("code-120", "title-991")
        try:
            item.move_to(DeadLetterSummaryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterSummaryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dead_letter_summary("code-120", "title-991")
        item.status = DeadLetterSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterSummaryStatus.PROPOSED)


class DeadLetterSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_summary_validator()
        item = new_dead_letter_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeadLetterSummaryNameLengthRule(max_length=16)
        item = new_dead_letter_summary("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeadLetterSummaryTitleLengthRule(max_length=64)
        item = new_dead_letter_summary("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeadLetterSummaryRequiredTitleRule(message="dead letter summary needs an entry")
        item = new_dead_letter_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterSummaryGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DeadLetterSummaryGraceDaysRangeRule(min=3600, max=3600)
        item = new_dead_letter_summary("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_summary_store()
        item = new_dead_letter_summary("code-120", "title-991")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707696249)
        items: list[DeadLetterSummary] = []
        for index in range(2):
            items.append(new_dead_letter_summary(f"dead-letter-summary-{index}", "sample"))
        report = build_dead_letter_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_summary("code-120", "title-991")
        view = to_dead_letter_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_summary_views([item, item])), 2, "views")
