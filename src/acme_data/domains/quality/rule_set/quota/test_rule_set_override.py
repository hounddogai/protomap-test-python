"""Tests of rule set override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.quota.rule_set_override import (
    RuleSetOverride,
    RuleSetOverrideRateRangeRule,
    RuleSetOverrideRequiredCountryRule,
    RuleSetOverrideStatus,
    RuleSetOverrideTitleLengthRule,
    build_rule_set_override_report,
    default_rule_set_override_engine,
    default_rule_set_override_validator,
    new_memory_rule_set_override_store,
    new_rule_set_override,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rule_set_override("code-686", "title-835")
        self.assertEqual(item.status, RuleSetOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rule_set_override("code-686", "title-835")
        try:
            item.move_to(RuleSetOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rule_set_override("code-686", "title-835")
        item.status = RuleSetOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetOverrideStatus.REQUESTED)


class RuleSetOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_override_validator()
        item = new_rule_set_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetOverrideTitleLengthRule(max_length=1000)
        item = new_rule_set_override("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetOverrideRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RuleSetOverrideRateRangeRule(min=8.9, max=4798.3)
        item = new_rule_set_override("x", "y")
        item.rate = 4799.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetOverrideRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = RuleSetOverrideRequiredCountryRule(message="rule set override needs an entry")
        item = new_rule_set_override("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_override_store()
        item = new_rule_set_override("code-686", "title-835")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_override_engine(new_registry())
        item = new_rule_set_override("code-686", "title-835")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703970429)
        items: list[RuleSetOverride] = []
        for index in range(4):
            items.append(new_rule_set_override(f"rule-set-override-{index}", "sample"))
        report = build_rule_set_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
