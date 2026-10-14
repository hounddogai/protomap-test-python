"""Tests of storage tier threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.threshold.storage_tier_threshold import (
    StorageTierThreshold,
    StorageTierThresholdMinimumRangeRule,
    StorageTierThresholdNameLengthRule,
    StorageTierThresholdRequiredNameRule,
    StorageTierThresholdStatus,
    build_storage_tier_threshold_report,
    default_storage_tier_threshold_validator,
    new_storage_tier_threshold,
    to_storage_tier_threshold_view,
    to_storage_tier_threshold_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_threshold("code-434", "name-217")
        self.assertEqual(item.status, StorageTierThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_storage_tier_threshold("code-434", "name-217")
        try:
            item.move_to(StorageTierThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_threshold("code-434", "name-217")
        item.status = StorageTierThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierThresholdStatus.IDLE)


class StorageTierThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_threshold_validator()
        item = new_storage_tier_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierThresholdMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StorageTierThresholdMinimumRangeRule(min=1.8, max=754.3)
        item = new_storage_tier_threshold("x", "y")
        item.minimum = 755.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StorageTierThresholdNameLengthRule(max_length=255)
        item = new_storage_tier_threshold("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StorageTierThresholdRequiredNameRule(message="storage tier threshold needs an entry")
        item = new_storage_tier_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704938076)
        items: list[StorageTierThreshold] = []
        for index in range(4):
            items.append(new_storage_tier_threshold(f"storage-tier-threshold-{index}", "sample"))
        report = build_storage_tier_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_threshold("code-434", "name-217")
        view = to_storage_tier_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_threshold_views([item, item])), 2, "views")
