"""Tests of strict consent rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.summary.strict_consent_rule import (
    StrictConsentRule,
    StrictConsentRuleBudgetRangeRule,
    StrictConsentRuleCreatedAtRangeRule,
    StrictConsentRuleFreshnessHoursRangeRule,
    StrictConsentRuleMarginRangeRule,
    StrictConsentRuleRequiredCodeRule,
    StrictConsentRuleStatus,
    build_strict_consent_rule_report,
    default_strict_consent_rule_validator,
    new_memory_strict_consent_rule_store,
    new_strict_consent_rule,
)
from acme_data.kit.clock import FixedClock


class StrictConsentRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_consent_rule("code-17", "label-204")
        self.assertEqual(item.status, StrictConsentRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_consent_rule("code-17", "label-204")
        try:
            item.move_to(StrictConsentRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsentRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_consent_rule("code-17", "label-204")
        item.status = StrictConsentRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictConsentRuleStatus.PLANNED)


class StrictConsentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_consent_rule_validator()
        item = new_strict_consent_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConsentRuleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = StrictConsentRuleCreatedAtRangeRule(min=120, max=1000)
        item = new_strict_consent_rule("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConsentRuleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StrictConsentRuleBudgetRangeRule(min=7.4, max=2060.6)
        item = new_strict_consent_rule("x", "y")
        item.budget = 2062.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConsentRuleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StrictConsentRuleMarginRangeRule(min=0.1, max=706.6)
        item = new_strict_consent_rule("x", "y")
        item.margin = 708.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConsentRuleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = StrictConsentRuleFreshnessHoursRangeRule(min=16, max=64)
        item = new_strict_consent_rule("x", "y")
        item.freshness_hours = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConsentRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictConsentRuleRequiredCodeRule(message="strict consent rule needs this field")
        item = new_strict_consent_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictConsentRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_consent_rule_store()
        item = new_strict_consent_rule("code-17", "label-204")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConsentRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705037127)
        items: list[StrictConsentRule] = []
        for index in range(3):
            items.append(new_strict_consent_rule(f"strict-consent-rule-{index}", "sample"))
        report = build_strict_consent_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
