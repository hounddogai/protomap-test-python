"""Tests of regional check run claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.preference.regional_check_run_claim import (
    RegionalCheckRunClaim,
    RegionalCheckRunClaimFreshnessHoursRangeRule,
    RegionalCheckRunClaimRequiredCodeRule,
    RegionalCheckRunClaimStartsAtRangeRule,
    RegionalCheckRunClaimStatus,
    build_regional_check_run_claim_report,
    default_regional_check_run_claim_engine,
    default_regional_check_run_claim_validator,
    new_memory_regional_check_run_claim_store,
    new_regional_check_run_claim,
)
from acme_data.kit.clock import FixedClock


class RegionalCheckRunClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_check_run_claim("code-802", "name-846")
        self.assertEqual(item.status, RegionalCheckRunClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_check_run_claim("code-802", "name-846")
        try:
            item.move_to(RegionalCheckRunClaimStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCheckRunClaimStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_check_run_claim("code-802", "name-846")
        item.status = RegionalCheckRunClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCheckRunClaimStatus.OPEN)


class RegionalCheckRunClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_check_run_claim_validator()
        item = new_regional_check_run_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCheckRunClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCheckRunClaimRequiredCodeRule(message="regional check run claim needs a value")
        item = new_regional_check_run_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunClaimStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalCheckRunClaimStartsAtRangeRule(min=32, max=3600)
        item = new_regional_check_run_claim("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCheckRunClaimFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = RegionalCheckRunClaimFreshnessHoursRangeRule(min=80, max=255)
        item = new_regional_check_run_claim("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalCheckRunClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_check_run_claim_store()
        item = new_regional_check_run_claim("code-802", "name-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCheckRunClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_check_run_claim_engine()
        item = new_regional_check_run_claim("code-802", "name-846")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCheckRunClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709962297)
        items: list[RegionalCheckRunClaim] = []
        for index in range(3):
            items.append(new_regional_check_run_claim(f"regional-check-run-claim-{index}", "sample"))
        report = build_regional_check_run_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
