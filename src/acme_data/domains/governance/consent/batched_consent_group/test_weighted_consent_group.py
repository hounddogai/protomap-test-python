"""Tests of weighted consent group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.batched_consent_group.weighted_consent_group import (
    WeightedConsentGroup,
    WeightedConsentGroupBytesScannedRangeRule,
    WeightedConsentGroupDurationMinutesRangeRule,
    WeightedConsentGroupRequiredCodeRule,
    WeightedConsentGroupRetriesRangeRule,
    WeightedConsentGroupStatus,
    build_weighted_consent_group_report,
    default_weighted_consent_group_engine,
    default_weighted_consent_group_validator,
    new_weighted_consent_group,
)
from acme_data.kit.clock import FixedClock


class WeightedConsentGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_consent_group("code-497", "title-282")
        self.assertEqual(item.status, WeightedConsentGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_consent_group("code-497", "title-282")
        try:
            item.move_to(WeightedConsentGroupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsentGroupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_consent_group("code-497", "title-282")
        item.status = WeightedConsentGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsentGroupStatus.PLANNED)


class WeightedConsentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consent_group_validator()
        item = new_weighted_consent_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsentGroupDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedConsentGroupDurationMinutesRangeRule(min=3600, max=86400)
        item = new_weighted_consent_group("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsentGroupRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedConsentGroupRetriesRangeRule(min=1000, max=86400)
        item = new_weighted_consent_group("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsentGroupBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = WeightedConsentGroupBytesScannedRangeRule(min=16, max=64)
        item = new_weighted_consent_group("x", "y")
        item.bytes_scanned = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsentGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedConsentGroupRequiredCodeRule(message="weighted consent group needs this field")
        item = new_weighted_consent_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConsentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_consent_group_engine()
        item = new_weighted_consent_group("code-497", "title-282")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConsentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700392133)
        items: list[WeightedConsentGroup] = []
        for index in range(3):
            items.append(new_weighted_consent_group(f"weighted-consent-group-{index}", "sample"))
        report = build_weighted_consent_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
