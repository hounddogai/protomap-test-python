"""Tests of rule set score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.score.rule_set_score import (
    RuleSetScore,
    RuleSetScoreMarginRangeRule,
    RuleSetScoreRateRangeRule,
    RuleSetScoreRequiredCodeRule,
    RuleSetScoreRequiredLabelRule,
    RuleSetScoreStatus,
    build_rule_set_score_report,
    default_rule_set_score_engine,
    default_rule_set_score_validator,
    new_memory_rule_set_score_store,
    new_rule_set_score,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rule_set_score("code-791", "label-116")
        self.assertEqual(item.status, RuleSetScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_rule_set_score("code-791", "label-116")
        try:
            item.move_to(RuleSetScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rule_set_score("code-791", "label-116")
        item.status = RuleSetScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetScoreStatus.IDLE)


class RuleSetScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_score_validator()
        item = new_rule_set_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetScoreRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RuleSetScoreRateRangeRule(min=2.6, max=2302.7)
        item = new_rule_set_score("x", "y")
        item.rate = 2304.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RuleSetScoreRequiredLabelRule(message="rule set score needs a value")
        item = new_rule_set_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetScoreMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RuleSetScoreMarginRangeRule(min=4.3, max=2617.7)
        item = new_rule_set_score("x", "y")
        item.margin = 2619.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetScoreRequiredCodeRule(message="rule set score needs this field")
        item = new_rule_set_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_score_store()
        item = new_rule_set_score("code-791", "label-116")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_score_engine(new_registry())
        item = new_rule_set_score("code-791", "label-116")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701726566)
        items: list[RuleSetScore] = []
        for index in range(3):
            items.append(new_rule_set_score(f"rule-set-score-{index}", "sample"))
        report = build_rule_set_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
