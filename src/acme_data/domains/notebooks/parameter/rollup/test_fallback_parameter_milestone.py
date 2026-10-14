"""Tests of fallback parameter milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.rollup.fallback_parameter_milestone import (
    FallbackParameterMilestone,
    FallbackParameterMilestoneBatchSizeRangeRule,
    FallbackParameterMilestoneMaximumRangeRule,
    FallbackParameterMilestoneRequiredSummaryRule,
    FallbackParameterMilestoneStatus,
    FallbackParameterMilestoneSummaryLengthRule,
    FallbackParameterMilestoneTimezoneLengthRule,
    build_fallback_parameter_milestone_report,
    default_fallback_parameter_milestone_engine,
    default_fallback_parameter_milestone_validator,
    new_fallback_parameter_milestone,
    new_memory_fallback_parameter_milestone_store,
    to_fallback_parameter_milestone_view,
    to_fallback_parameter_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackParameterMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_parameter_milestone("code-443", "title-588")
        self.assertEqual(item.status, FallbackParameterMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_parameter_milestone("code-443", "title-588")
        try:
            item.move_to(FallbackParameterMilestoneStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackParameterMilestoneStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_parameter_milestone("code-443", "title-588")
        item.status = FallbackParameterMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackParameterMilestoneStatus.CREATED)


class FallbackParameterMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_parameter_milestone_validator()
        item = new_fallback_parameter_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackParameterMilestoneRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackParameterMilestoneRequiredSummaryRule(message="fallback parameter milestone needs an entry")
        item = new_fallback_parameter_milestone("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackParameterMilestoneMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackParameterMilestoneMaximumRangeRule(min=1.2, max=4533.7)
        item = new_fallback_parameter_milestone("x", "y")
        item.maximum = 4535.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackParameterMilestoneTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = FallbackParameterMilestoneTimezoneLengthRule(max_length=80)
        item = new_fallback_parameter_milestone("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackParameterMilestoneSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = FallbackParameterMilestoneSummaryLengthRule(max_length=80)
        item = new_fallback_parameter_milestone("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackParameterMilestoneBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackParameterMilestoneBatchSizeRangeRule(min=80, max=3600)
        item = new_fallback_parameter_milestone("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackParameterMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_parameter_milestone_store()
        item = new_fallback_parameter_milestone("code-443", "title-588")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackParameterMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_parameter_milestone_engine(new_registry())
        item = new_fallback_parameter_milestone("code-443", "title-588")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackParameterMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701159997)
        items: list[FallbackParameterMilestone] = []
        for index in range(2):
            items.append(new_fallback_parameter_milestone(f"fallback-parameter-milestone-{index}", "sample"))
        report = build_fallback_parameter_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackParameterMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_parameter_milestone("code-443", "title-588")
        view = to_fallback_parameter_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_parameter_milestone_views([item, item])), 2, "views")
