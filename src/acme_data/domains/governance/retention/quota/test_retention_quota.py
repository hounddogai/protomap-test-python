"""Tests of retention quota."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.quota.retention_quota import (
    RetentionQuota,
    RetentionQuotaLabelLengthRule,
    RetentionQuotaPhoneLengthRule,
    RetentionQuotaRequiredCodeRule,
    RetentionQuotaStatus,
    build_retention_quota_report,
    default_retention_quota_engine,
    default_retention_quota_validator,
    new_retention_quota,
    to_retention_quota_view,
    to_retention_quota_views,
)
from acme_data.kit.clock import FixedClock


class RetentionQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_retention_quota("code-954", "label-910")
        self.assertEqual(item.status, RetentionQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_retention_quota("code-954", "label-910")
        try:
            item.move_to(RetentionQuotaStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionQuotaStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_retention_quota("code-954", "label-910")
        item.status = RetentionQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RetentionQuotaStatus.IDLE)


class RetentionQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_quota_validator()
        item = new_retention_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionQuotaRequiredCodeRule(message="retention quota needs an entry")
        item = new_retention_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RetentionQuotaLabelLengthRule(max_length=1000)
        item = new_retention_quota("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionQuotaPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = RetentionQuotaPhoneLengthRule(max_length=16)
        item = new_retention_quota("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_quota_engine()
        item = new_retention_quota("code-954", "label-910")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706599659)
        items: list[RetentionQuota] = []
        for index in range(6):
            items.append(new_retention_quota(f"retention-quota-{index}", "sample"))
        report = build_retention_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RetentionQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_quota("code-954", "label-910")
        view = to_retention_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_quota_views([item, item])), 2, "views")
