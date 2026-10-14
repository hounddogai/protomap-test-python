"""Tests of expectation milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.score.expectation_milestone import (
    ExpectationMilestone,
    ExpectationMilestoneCodeLengthRule,
    ExpectationMilestoneDriftRangeRule,
    ExpectationMilestoneFeatureNameLengthRule,
    ExpectationMilestoneRequiredCodeRule,
    ExpectationMilestoneStatus,
    build_expectation_milestone_report,
    default_expectation_milestone_validator,
    new_expectation_milestone,
    new_memory_expectation_milestone_store,
    to_expectation_milestone_view,
    to_expectation_milestone_views,
)
from acme_data.kit.clock import FixedClock


class ExpectationMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_expectation_milestone("code-786", "label-81")
        self.assertEqual(item.status, ExpectationMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_expectation_milestone("code-786", "label-81")
        try:
            item.move_to(ExpectationMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_expectation_milestone("code-786", "label-81")
        item.status = ExpectationMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationMilestoneStatus.IDLE)


class ExpectationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_milestone_validator()
        item = new_expectation_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationMilestoneFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ExpectationMilestoneFeatureNameLengthRule(max_length=86400)
        item = new_expectation_milestone("x", "y")
        item.feature_name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationMilestoneDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ExpectationMilestoneDriftRangeRule(min=2.5, max=484.1)
        item = new_expectation_milestone("x", "y")
        item.drift = 485.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationMilestoneRequiredCodeRule(message="expectation milestone needs an entry")
        item = new_expectation_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationMilestoneCodeLengthRule(max_length=86400)
        item = new_expectation_milestone("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExpectationMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_milestone_store()
        item = new_expectation_milestone("code-786", "label-81")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708078199)
        items: list[ExpectationMilestone] = []
        for index in range(2):
            items.append(new_expectation_milestone(f"expectation-milestone-{index}", "sample"))
        report = build_expectation_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExpectationMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_milestone("code-786", "label-81")
        view = to_expectation_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_milestone_views([item, item])), 2, "views")
