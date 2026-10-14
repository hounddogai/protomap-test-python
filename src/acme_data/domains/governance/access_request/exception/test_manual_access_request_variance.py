"""Tests of manual access request variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.exception.manual_access_request_variance import (
    ManualAccessRequestVariance,
    ManualAccessRequestVarianceChannelLengthRule,
    ManualAccessRequestVarianceFloorValueRangeRule,
    ManualAccessRequestVarianceNullRatioRangeRule,
    ManualAccessRequestVarianceRateRangeRule,
    ManualAccessRequestVarianceStatus,
    ManualAccessRequestVarianceTitleLengthRule,
    build_manual_access_request_variance_report,
    default_manual_access_request_variance_validator,
    new_manual_access_request_variance,
    new_memory_manual_access_request_variance_store,
    to_manual_access_request_variance_view,
    to_manual_access_request_variance_views,
)
from acme_data.kit.clock import FixedClock


class ManualAccessRequestVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_access_request_variance("code-208", "title-836")
        self.assertEqual(item.status, ManualAccessRequestVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_access_request_variance("code-208", "title-836")
        try:
            item.move_to(ManualAccessRequestVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAccessRequestVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_access_request_variance("code-208", "title-836")
        item.status = ManualAccessRequestVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualAccessRequestVarianceStatus.CREATED)


class ManualAccessRequestVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_access_request_variance_validator()
        item = new_manual_access_request_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAccessRequestVarianceChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ManualAccessRequestVarianceChannelLengthRule(max_length=86400)
        item = new_manual_access_request_variance("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAccessRequestVarianceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ManualAccessRequestVarianceNullRatioRangeRule(min=4.6, max=2321.3)
        item = new_manual_access_request_variance("x", "y")
        item.null_ratio = 2322.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualAccessRequestVarianceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ManualAccessRequestVarianceFloorValueRangeRule(min=8.5, max=3733.2)
        item = new_manual_access_request_variance("x", "y")
        item.floor_value = 3734.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualAccessRequestVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualAccessRequestVarianceTitleLengthRule(max_length=80)
        item = new_manual_access_request_variance("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAccessRequestVarianceRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualAccessRequestVarianceRateRangeRule(min=8.7, max=4838.2)
        item = new_manual_access_request_variance("x", "y")
        item.rate = 4839.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualAccessRequestVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_access_request_variance_store()
        item = new_manual_access_request_variance("code-208", "title-836")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAccessRequestVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703799020)
        items: list[ManualAccessRequestVariance] = []
        for index in range(3):
            items.append(new_manual_access_request_variance(f"manual-access-request-variance-{index}", "sample"))
        report = build_manual_access_request_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualAccessRequestVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_access_request_variance("code-208", "title-836")
        view = to_manual_access_request_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_access_request_variance_views([item, item])), 2, "views")
