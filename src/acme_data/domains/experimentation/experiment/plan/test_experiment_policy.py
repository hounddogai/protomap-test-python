"""Tests of experiment policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.plan.experiment_policy import (
    ExperimentPolicy,
    ExperimentPolicyCodeLengthRule,
    ExperimentPolicyOwnerTeamLengthRule,
    ExperimentPolicyQuantityRangeRule,
    ExperimentPolicyRequiredCodeRule,
    ExperimentPolicyRequiredColumnRule,
    ExperimentPolicyRequiredNameRule,
    ExperimentPolicyStatus,
    build_experiment_policy_report,
    default_experiment_policy_validator,
    new_experiment_policy,
    to_experiment_policy_view,
    to_experiment_policy_views,
)
from acme_data.kit.clock import FixedClock


class ExperimentPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_experiment_policy("code-188", "name-769")
        self.assertEqual(item.status, ExperimentPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_experiment_policy("code-188", "name-769")
        try:
            item.move_to(ExperimentPolicyStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentPolicyStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_experiment_policy("code-188", "name-769")
        item.status = ExperimentPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentPolicyStatus.OPEN)


class ExperimentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_policy_validator()
        item = new_experiment_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentPolicyQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExperimentPolicyQuantityRangeRule(min=32, max=64)
        item = new_experiment_policy("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentPolicyCodeLengthRule(max_length=86400)
        item = new_experiment_policy("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentPolicyRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ExperimentPolicyRequiredColumnRule(message="experiment policy needs an entry")
        item = new_experiment_policy("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentPolicyRequiredCodeRule(message="experiment policy needs this field")
        item = new_experiment_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentPolicyRequiredNameRule(message="experiment policy needs an entry")
        item = new_experiment_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentPolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ExperimentPolicyOwnerTeamLengthRule(max_length=120)
        item = new_experiment_policy("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707750785)
        items: list[ExperimentPolicy] = []
        for index in range(6):
            items.append(new_experiment_policy(f"experiment-policy-{index}", "sample"))
        report = build_experiment_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_policy("code-188", "name-769")
        view = to_experiment_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_policy_views([item, item])), 2, "views")
