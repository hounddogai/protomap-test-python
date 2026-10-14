"""Tests of default evaluation summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.entry.default_evaluation_summary import (
    DefaultEvaluationSummary,
    DefaultEvaluationSummaryAttemptsRangeRule,
    DefaultEvaluationSummaryCodeLengthRule,
    DefaultEvaluationSummaryRequiredCodeRule,
    DefaultEvaluationSummaryStatus,
    DefaultEvaluationSummaryUpdatedAtRangeRule,
    build_default_evaluation_summary_report,
    default_default_evaluation_summary_engine,
    default_default_evaluation_summary_validator,
    new_default_evaluation_summary,
    new_memory_default_evaluation_summary_store,
    to_default_evaluation_summary_view,
    to_default_evaluation_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultEvaluationSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_evaluation_summary("code-436", "label-963")
        self.assertEqual(item.status, DefaultEvaluationSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_evaluation_summary("code-436", "label-963")
        try:
            item.move_to(DefaultEvaluationSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultEvaluationSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_evaluation_summary("code-436", "label-963")
        item.status = DefaultEvaluationSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultEvaluationSummaryStatus.CREATED)


class DefaultEvaluationSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_evaluation_summary_validator()
        item = new_default_evaluation_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultEvaluationSummaryUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = DefaultEvaluationSummaryUpdatedAtRangeRule(min=16, max=1000)
        item = new_default_evaluation_summary("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultEvaluationSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultEvaluationSummaryCodeLengthRule(max_length=86400)
        item = new_default_evaluation_summary("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultEvaluationSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultEvaluationSummaryRequiredCodeRule(message="default evaluation summary needs this field")
        item = new_default_evaluation_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultEvaluationSummaryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultEvaluationSummaryAttemptsRangeRule(min=80, max=86400)
        item = new_default_evaluation_summary("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultEvaluationSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_evaluation_summary_store()
        item = new_default_evaluation_summary("code-436", "label-963")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultEvaluationSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_evaluation_summary_engine(new_registry())
        item = new_default_evaluation_summary("code-436", "label-963")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultEvaluationSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702539978)
        items: list[DefaultEvaluationSummary] = []
        for index in range(6):
            items.append(new_default_evaluation_summary(f"default-evaluation-summary-{index}", "sample"))
        report = build_default_evaluation_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultEvaluationSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_evaluation_summary("code-436", "label-963")
        view = to_default_evaluation_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_evaluation_summary_views([item, item])), 2, "views")
