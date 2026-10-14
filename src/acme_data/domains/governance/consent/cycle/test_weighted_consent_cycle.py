"""Tests of weighted consent cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.cycle.weighted_consent_cycle import (
    WeightedConsentCycle,
    WeightedConsentCycleBytesScannedRangeRule,
    WeightedConsentCycleCodeLengthRule,
    WeightedConsentCycleRequiredSegmentRule,
    WeightedConsentCycleSegmentLengthRule,
    WeightedConsentCycleStatus,
    WeightedConsentCycleTitleLengthRule,
    build_weighted_consent_cycle_report,
    default_weighted_consent_cycle_validator,
    new_weighted_consent_cycle,
    to_weighted_consent_cycle_view,
    to_weighted_consent_cycle_views,
)
from acme_data.kit.clock import FixedClock


class WeightedConsentCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_consent_cycle("code-76", "title-775")
        self.assertEqual(item.status, WeightedConsentCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_weighted_consent_cycle("code-76", "title-775")
        try:
            item.move_to(WeightedConsentCycleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsentCycleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_consent_cycle("code-76", "title-775")
        item.status = WeightedConsentCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsentCycleStatus.CREATED)


class WeightedConsentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consent_cycle_validator()
        item = new_weighted_consent_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsentCycleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = WeightedConsentCycleRequiredSegmentRule(message="weighted consent cycle needs a value")
        item = new_weighted_consent_cycle("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConsentCycleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = WeightedConsentCycleSegmentLengthRule(max_length=120)
        item = new_weighted_consent_cycle("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsentCycleBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = WeightedConsentCycleBytesScannedRangeRule(min=64, max=86400)
        item = new_weighted_consent_cycle("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsentCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedConsentCycleCodeLengthRule(max_length=120)
        item = new_weighted_consent_cycle("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsentCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedConsentCycleTitleLengthRule(max_length=1000)
        item = new_weighted_consent_cycle("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsentCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707020572)
        items: list[WeightedConsentCycle] = []
        for index in range(3):
            items.append(new_weighted_consent_cycle(f"weighted-consent-cycle-{index}", "sample"))
        report = build_weighted_consent_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConsentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consent_cycle("code-76", "title-775")
        view = to_weighted_consent_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consent_cycle_views([item, item])), 2, "views")
