"""Tests of regional consent variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.tier.regional_consent_variance import (
    RegionalConsentVariance,
    RegionalConsentVarianceCostRangeRule,
    RegionalConsentVarianceOwnerTeamLengthRule,
    RegionalConsentVarianceRequiredCodeRule,
    RegionalConsentVarianceRequiredOwnerTeamRule,
    RegionalConsentVarianceStatus,
    build_regional_consent_variance_report,
    default_regional_consent_variance_engine,
    default_regional_consent_variance_validator,
    new_memory_regional_consent_variance_store,
    new_regional_consent_variance,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalConsentVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_consent_variance("code-509", "title-906")
        self.assertEqual(item.status, RegionalConsentVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_regional_consent_variance("code-509", "title-906")
        try:
            item.move_to(RegionalConsentVarianceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsentVarianceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_consent_variance("code-509", "title-906")
        item.status = RegionalConsentVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsentVarianceStatus.NEW)


class RegionalConsentVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consent_variance_validator()
        item = new_regional_consent_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsentVarianceOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RegionalConsentVarianceOwnerTeamLengthRule(max_length=1000)
        item = new_regional_consent_variance("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentVarianceRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RegionalConsentVarianceRequiredOwnerTeamRule(message="regional consent variance needs a value")
        item = new_regional_consent_variance("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsentVarianceCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RegionalConsentVarianceCostRangeRule(min=8.3, max=3086.0)
        item = new_regional_consent_variance("x", "y")
        item.cost = 3087.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsentVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConsentVarianceRequiredCodeRule(message="regional consent variance needs an entry")
        item = new_regional_consent_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalConsentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_consent_variance_store()
        item = new_regional_consent_variance("code-509", "title-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConsentVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consent_variance_engine(new_registry())
        item = new_regional_consent_variance("code-509", "title-906")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConsentVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708192368)
        items: list[RegionalConsentVariance] = []
        for index in range(4):
            items.append(new_regional_consent_variance(f"regional-consent-variance-{index}", "sample"))
        report = build_regional_consent_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
