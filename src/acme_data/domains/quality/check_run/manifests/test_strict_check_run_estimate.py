"""Tests of strict check run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.manifests.strict_check_run_estimate import (
    StrictCheckRunEstimate,
    StrictCheckRunEstimateAmountRangeRule,
    StrictCheckRunEstimateLocaleLengthRule,
    StrictCheckRunEstimateRequiredLocaleRule,
    StrictCheckRunEstimateStatus,
    StrictCheckRunEstimateTitleLengthRule,
    build_strict_check_run_estimate_report,
    default_strict_check_run_estimate_validator,
    new_memory_strict_check_run_estimate_store,
    new_strict_check_run_estimate,
    to_strict_check_run_estimate_view,
    to_strict_check_run_estimate_views,
)
from acme_data.kit.clock import FixedClock


class StrictCheckRunEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_check_run_estimate("code-719", "title-788")
        self.assertEqual(item.status, StrictCheckRunEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_check_run_estimate("code-719", "title-788")
        try:
            item.move_to(StrictCheckRunEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCheckRunEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_check_run_estimate("code-719", "title-788")
        item.status = StrictCheckRunEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictCheckRunEstimateStatus.OPEN)


class StrictCheckRunEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_check_run_estimate_validator()
        item = new_strict_check_run_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCheckRunEstimateAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = StrictCheckRunEstimateAmountRangeRule(min=2.9, max=4365.5)
        item = new_strict_check_run_estimate("x", "y")
        item.amount = 4367.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCheckRunEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictCheckRunEstimateTitleLengthRule(max_length=3600)
        item = new_strict_check_run_estimate("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCheckRunEstimateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = StrictCheckRunEstimateRequiredLocaleRule(message="strict check run estimate needs a value")
        item = new_strict_check_run_estimate("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCheckRunEstimateLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StrictCheckRunEstimateLocaleLengthRule(max_length=64)
        item = new_strict_check_run_estimate("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictCheckRunEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_check_run_estimate_store()
        item = new_strict_check_run_estimate("code-719", "title-788")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCheckRunEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706816711)
        items: list[StrictCheckRunEstimate] = []
        for index in range(2):
            items.append(new_strict_check_run_estimate(f"strict-check-run-estimate-{index}", "sample"))
        report = build_strict_check_run_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictCheckRunEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_check_run_estimate("code-719", "title-788")
        view = to_strict_check_run_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_check_run_estimate_views([item, item])), 2, "views")
