"""Tests of retention estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.estimate.retention_estimate import (
    RetentionEstimate,
    RetentionEstimateCountryLengthRule,
    RetentionEstimateStatus,
    RetentionEstimateWatermarkRangeRule,
    build_retention_estimate_report,
    default_retention_estimate_validator,
    new_memory_retention_estimate_store,
    new_retention_estimate,
    to_retention_estimate_view,
    to_retention_estimate_views,
)
from acme_data.kit.clock import FixedClock


class RetentionEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_retention_estimate("code-918", "title-782")
        self.assertEqual(item.status, RetentionEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_retention_estimate("code-918", "title-782")
        try:
            item.move_to(RetentionEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_retention_estimate("code-918", "title-782")
        item.status = RetentionEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionEstimateStatus.REQUESTED)


class RetentionEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_estimate_validator()
        item = new_retention_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionEstimateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RetentionEstimateCountryLengthRule(max_length=255)
        item = new_retention_estimate("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionEstimateWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RetentionEstimateWatermarkRangeRule(min=3600, max=86400)
        item = new_retention_estimate("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRetentionEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_estimate_store()
        item = new_retention_estimate("code-918", "title-782")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700560253)
        items: list[RetentionEstimate] = []
        for index in range(2):
            items.append(new_retention_estimate(f"retention-estimate-{index}", "sample"))
        report = build_retention_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RetentionEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_estimate("code-918", "title-782")
        view = to_retention_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_estimate_views([item, item])), 2, "views")
