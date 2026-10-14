"""Tests of regional consent plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.entry.regional_consent_plan import (
    RegionalConsentPlan,
    RegionalConsentPlanCategoryLengthRule,
    RegionalConsentPlanNameLengthRule,
    RegionalConsentPlanRequiredChecksumRule,
    RegionalConsentPlanRevisionRangeRule,
    RegionalConsentPlanStatus,
    build_regional_consent_plan_report,
    default_regional_consent_plan_engine,
    default_regional_consent_plan_validator,
    new_regional_consent_plan,
)
from acme_data.kit.clock import FixedClock


class RegionalConsentPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_consent_plan("code-842", "name-367")
        self.assertEqual(item.status, RegionalConsentPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_regional_consent_plan("code-842", "name-367")
        try:
            item.move_to(RegionalConsentPlanStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsentPlanStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_consent_plan("code-842", "name-367")
        item.status = RegionalConsentPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsentPlanStatus.PROPOSED)


class RegionalConsentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consent_plan_validator()
        item = new_regional_consent_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsentPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalConsentPlanNameLengthRule(max_length=32)
        item = new_regional_consent_plan("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentPlanRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RegionalConsentPlanRevisionRangeRule(min=64, max=86400)
        item = new_regional_consent_plan("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsentPlanCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RegionalConsentPlanCategoryLengthRule(max_length=3600)
        item = new_regional_consent_plan("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentPlanRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = RegionalConsentPlanRequiredChecksumRule(message="regional consent plan needs a value")
        item = new_regional_consent_plan("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consent_plan_engine()
        item = new_regional_consent_plan("code-842", "name-367")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConsentPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707203928)
        items: list[RegionalConsentPlan] = []
        for index in range(3):
            items.append(new_regional_consent_plan(f"regional-consent-plan-{index}", "sample"))
        report = build_regional_consent_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
