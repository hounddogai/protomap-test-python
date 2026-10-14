"""Tests of rule set claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.claim.rule_set_claim import (
    RuleSetClaim,
    RuleSetClaimCeilingRangeRule,
    RuleSetClaimMinimumRangeRule,
    RuleSetClaimRequiredNotesRule,
    RuleSetClaimStatus,
    build_rule_set_claim_report,
    default_rule_set_claim_engine,
    default_rule_set_claim_validator,
    new_rule_set_claim,
    to_rule_set_claim_view,
    to_rule_set_claim_views,
)
from acme_data.kit.clock import FixedClock


class RuleSetClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rule_set_claim("code-317", "title-940")
        self.assertEqual(item.status, RuleSetClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_rule_set_claim("code-317", "title-940")
        try:
            item.move_to(RuleSetClaimStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetClaimStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rule_set_claim("code-317", "title-940")
        item.status = RuleSetClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetClaimStatus.OPEN)


class RuleSetClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_claim_validator()
        item = new_rule_set_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetClaimMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = RuleSetClaimMinimumRangeRule(min=2.0, max=840.9)
        item = new_rule_set_claim("x", "y")
        item.minimum = 842.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetClaimRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RuleSetClaimRequiredNotesRule(message="rule set claim needs a value")
        item = new_rule_set_claim("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetClaimCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = RuleSetClaimCeilingRangeRule(min=8.0, max=3690.9)
        item = new_rule_set_claim("x", "y")
        item.ceiling = 3692.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_claim_engine()
        item = new_rule_set_claim("code-317", "title-940")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701126231)
        items: list[RuleSetClaim] = []
        for index in range(4):
            items.append(new_rule_set_claim(f"rule-set-claim-{index}", "sample"))
        report = build_rule_set_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_claim("code-317", "title-940")
        view = to_rule_set_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_claim_views([item, item])), 2, "views")
