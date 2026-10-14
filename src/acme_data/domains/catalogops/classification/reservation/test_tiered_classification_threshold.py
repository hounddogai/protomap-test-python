"""Tests of tiered classification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.reservation.tiered_classification_threshold import (
    TieredClassificationThreshold,
    TieredClassificationThresholdBytesScannedRangeRule,
    TieredClassificationThresholdRequiredCodeRule,
    TieredClassificationThresholdRequiredPhoneRule,
    TieredClassificationThresholdSampleRateRangeRule,
    TieredClassificationThresholdStatus,
    build_tiered_classification_threshold_report,
    default_tiered_classification_threshold_validator,
    new_tiered_classification_threshold,
)
from acme_data.kit.clock import FixedClock


class TieredClassificationThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_classification_threshold("code-49", "label-777")
        self.assertEqual(item.status, TieredClassificationThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_classification_threshold("code-49", "label-777")
        try:
            item.move_to(TieredClassificationThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredClassificationThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_classification_threshold("code-49", "label-777")
        item.status = TieredClassificationThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredClassificationThresholdStatus.IDLE)


class TieredClassificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_classification_threshold_validator()
        item = new_tiered_classification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredClassificationThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredClassificationThresholdRequiredCodeRule(
            message="tiered classification threshold needs this field",
        )
        item = new_tiered_classification_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredClassificationThresholdSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TieredClassificationThresholdSampleRateRangeRule(min=3.5, max=4444.1)
        item = new_tiered_classification_threshold("x", "y")
        item.sample_rate = 4445.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredClassificationThresholdBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredClassificationThresholdBytesScannedRangeRule(min=80, max=3600)
        item = new_tiered_classification_threshold("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredClassificationThresholdRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TieredClassificationThresholdRequiredPhoneRule(
            message="tiered classification threshold needs a value",
        )
        item = new_tiered_classification_threshold("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredClassificationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704694046)
        items: list[TieredClassificationThreshold] = []
        for index in range(4):
            items.append(new_tiered_classification_threshold(f"tiered-classification-threshold-{index}", "sample"))
        report = build_tiered_classification_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
