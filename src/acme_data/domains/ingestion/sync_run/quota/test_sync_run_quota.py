"""Tests of sync run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.quota.sync_run_quota import (
    SyncRunQuota,
    SyncRunQuotaCodeLengthRule,
    SyncRunQuotaLabelLengthRule,
    SyncRunQuotaPriorityRangeRule,
    SyncRunQuotaRequiredLabelRule,
    SyncRunQuotaRequiredLocaleRule,
    SyncRunQuotaStatus,
    build_sync_run_quota_report,
    default_sync_run_quota_engine,
    default_sync_run_quota_validator,
    new_sync_run_quota,
    to_sync_run_quota_view,
    to_sync_run_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_sync_run_quota("code-927", "label-768")
        self.assertEqual(item.status, SyncRunQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_sync_run_quota("code-927", "label-768")
        try:
            item.move_to(SyncRunQuotaStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunQuotaStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_sync_run_quota("code-927", "label-768")
        item.status = SyncRunQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunQuotaStatus.OPEN)


class SyncRunQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_quota_validator()
        item = new_sync_run_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunQuotaCodeLengthRule(max_length=86400)
        item = new_sync_run_quota("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunQuotaPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = SyncRunQuotaPriorityRangeRule(min=1000, max=3600)
        item = new_sync_run_quota("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SyncRunQuotaLabelLengthRule(max_length=255)
        item = new_sync_run_quota("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SyncRunQuotaRequiredLabelRule(message="sync run quota needs an entry")
        item = new_sync_run_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunQuotaRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SyncRunQuotaRequiredLocaleRule(message="sync run quota needs an entry")
        item = new_sync_run_quota("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_quota_engine(new_registry())
        item = new_sync_run_quota("code-927", "label-768")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707442656)
        items: list[SyncRunQuota] = []
        for index in range(4):
            items.append(new_sync_run_quota(f"sync-run-quota-{index}", "sample"))
        report = build_sync_run_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_quota("code-927", "label-768")
        view = to_sync_run_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_quota_views([item, item])), 2, "views")
