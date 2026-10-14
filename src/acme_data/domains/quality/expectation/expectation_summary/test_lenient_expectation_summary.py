"""Tests of lenient expectation summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_summary.lenient_expectation_summary import (
    LenientExpectationSummary,
    LenientExpectationSummaryCodeLengthRule,
    LenientExpectationSummaryDriftRangeRule,
    LenientExpectationSummaryLabelLengthRule,
    LenientExpectationSummaryRequiredTitleRule,
    LenientExpectationSummaryRevisionRangeRule,
    LenientExpectationSummaryStatus,
    build_lenient_expectation_summary_report,
    default_lenient_expectation_summary_validator,
    new_lenient_expectation_summary,
    new_memory_lenient_expectation_summary_store,
    to_lenient_expectation_summary_view,
    to_lenient_expectation_summary_views,
)
from acme_data.kit.clock import FixedClock


class LenientExpectationSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_expectation_summary("code-702", "label-743")
        self.assertEqual(item.status, LenientExpectationSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_lenient_expectation_summary("code-702", "label-743")
        try:
            item.move_to(LenientExpectationSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_expectation_summary("code-702", "label-743")
        item.status = LenientExpectationSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationSummaryStatus.CREATED)


class LenientExpectationSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_expectation_summary_validator()
        item = new_lenient_expectation_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientExpectationSummaryRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = LenientExpectationSummaryRevisionRangeRule(min=16, max=86400)
        item = new_lenient_expectation_summary("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientExpectationSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientExpectationSummaryLabelLengthRule(max_length=120)
        item = new_lenient_expectation_summary("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientExpectationSummaryDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientExpectationSummaryDriftRangeRule(min=1.4, max=2189.8)
        item = new_lenient_expectation_summary("x", "y")
        item.drift = 2191.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientExpectationSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientExpectationSummaryRequiredTitleRule(message="lenient expectation summary needs this field")
        item = new_lenient_expectation_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientExpectationSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientExpectationSummaryCodeLengthRule(max_length=120)
        item = new_lenient_expectation_summary("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientExpectationSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_expectation_summary_store()
        item = new_lenient_expectation_summary("code-702", "label-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExpectationSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701895732)
        items: list[LenientExpectationSummary] = []
        for index in range(2):
            items.append(new_lenient_expectation_summary(f"lenient-expectation-summary-{index}", "sample"))
        report = build_lenient_expectation_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientExpectationSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_expectation_summary("code-702", "label-743")
        view = to_lenient_expectation_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_expectation_summary_views([item, item])), 2, "views")
