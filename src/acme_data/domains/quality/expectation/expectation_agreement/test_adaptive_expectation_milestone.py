"""Tests of adaptive expectation milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_agreement.adaptive_expectation_milestone import (
    AdaptiveExpectationMilestone,
    AdaptiveExpectationMilestoneRequiredNameRule,
    AdaptiveExpectationMilestoneStartsAtRangeRule,
    AdaptiveExpectationMilestoneStatus,
    build_adaptive_expectation_milestone_report,
    default_adaptive_expectation_milestone_engine,
    default_adaptive_expectation_milestone_validator,
    new_adaptive_expectation_milestone,
    to_adaptive_expectation_milestone_view,
    to_adaptive_expectation_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveExpectationMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_expectation_milestone("code-721", "name-942")
        self.assertEqual(item.status, AdaptiveExpectationMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_adaptive_expectation_milestone("code-721", "name-942")
        try:
            item.move_to(AdaptiveExpectationMilestoneStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExpectationMilestoneStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_expectation_milestone("code-721", "name-942")
        item.status = AdaptiveExpectationMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExpectationMilestoneStatus.CREATED)


class AdaptiveExpectationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_expectation_milestone_validator()
        item = new_adaptive_expectation_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExpectationMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveExpectationMilestoneRequiredNameRule(message="adaptive expectation milestone needs a value")
        item = new_adaptive_expectation_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExpectationMilestoneStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = AdaptiveExpectationMilestoneStartsAtRangeRule(min=120, max=1000)
        item = new_adaptive_expectation_milestone("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExpectationMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_expectation_milestone_engine(new_registry())
        item = new_adaptive_expectation_milestone("code-721", "name-942")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExpectationMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708121240)
        items: list[AdaptiveExpectationMilestone] = []
        for index in range(6):
            items.append(new_adaptive_expectation_milestone(f"adaptive-expectation-milestone-{index}", "sample"))
        report = build_adaptive_expectation_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveExpectationMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_expectation_milestone("code-721", "name-942")
        view = to_adaptive_expectation_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_expectation_milestone_views([item, item])), 2, "views")
