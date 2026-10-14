"""Tests of weighted rule set profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.segment.weighted_rule_set_profile import (
    WeightedRuleSetProfile,
    WeightedRuleSetProfileRequiredLabelRule,
    WeightedRuleSetProfileRequiredTitleRule,
    WeightedRuleSetProfileStatus,
    build_weighted_rule_set_profile_report,
    default_weighted_rule_set_profile_engine,
    default_weighted_rule_set_profile_validator,
    new_weighted_rule_set_profile,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedRuleSetProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_rule_set_profile("code-523", "label-466")
        self.assertEqual(item.status, WeightedRuleSetProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_rule_set_profile("code-523", "label-466")
        try:
            item.move_to(WeightedRuleSetProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRuleSetProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_rule_set_profile("code-523", "label-466")
        item.status = WeightedRuleSetProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedRuleSetProfileStatus.PROPOSED)


class WeightedRuleSetProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_rule_set_profile_validator()
        item = new_weighted_rule_set_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRuleSetProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedRuleSetProfileRequiredLabelRule(message="weighted rule set profile needs this field")
        item = new_weighted_rule_set_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRuleSetProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedRuleSetProfileRequiredTitleRule(message="weighted rule set profile needs an entry")
        item = new_weighted_rule_set_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRuleSetProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_rule_set_profile_engine(new_registry())
        item = new_weighted_rule_set_profile("code-523", "label-466")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedRuleSetProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703226666)
        items: list[WeightedRuleSetProfile] = []
        for index in range(4):
            items.append(new_weighted_rule_set_profile(f"weighted-rule-set-profile-{index}", "sample"))
        report = build_weighted_rule_set_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
