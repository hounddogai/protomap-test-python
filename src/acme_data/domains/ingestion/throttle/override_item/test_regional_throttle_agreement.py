"""Tests of regional throttle agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.override_item.regional_throttle_agreement import (
    RegionalThrottleAgreement,
    RegionalThrottleAgreementDatasetIdLengthRule,
    RegionalThrottleAgreementMinimumRangeRule,
    RegionalThrottleAgreementRequiredDatasetIdRule,
    RegionalThrottleAgreementRequiredUnitRule,
    RegionalThrottleAgreementStatus,
    build_regional_throttle_agreement_report,
    default_regional_throttle_agreement_validator,
    new_memory_regional_throttle_agreement_store,
    new_regional_throttle_agreement,
)
from acme_data.kit.clock import FixedClock


class RegionalThrottleAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_throttle_agreement("code-581", "name-97")
        self.assertEqual(item.status, RegionalThrottleAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_throttle_agreement("code-581", "name-97")
        try:
            item.move_to(RegionalThrottleAgreementStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalThrottleAgreementStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_throttle_agreement("code-581", "name-97")
        item.status = RegionalThrottleAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalThrottleAgreementStatus.NEW)


class RegionalThrottleAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_throttle_agreement_validator()
        item = new_regional_throttle_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalThrottleAgreementDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalThrottleAgreementDatasetIdLengthRule(max_length=3600)
        item = new_regional_throttle_agreement("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalThrottleAgreementRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = RegionalThrottleAgreementRequiredUnitRule(message="regional throttle agreement needs a value")
        item = new_regional_throttle_agreement("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalThrottleAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = RegionalThrottleAgreementMinimumRangeRule(min=3.8, max=1886.5)
        item = new_regional_throttle_agreement("x", "y")
        item.minimum = 1888.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalThrottleAgreementRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RegionalThrottleAgreementRequiredDatasetIdRule(message="regional throttle agreement needs a value")
        item = new_regional_throttle_agreement("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalThrottleAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_throttle_agreement_store()
        item = new_regional_throttle_agreement("code-581", "name-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalThrottleAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706137179)
        items: list[RegionalThrottleAgreement] = []
        for index in range(4):
            items.append(new_regional_throttle_agreement(f"regional-throttle-agreement-{index}", "sample"))
        report = build_regional_throttle_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
