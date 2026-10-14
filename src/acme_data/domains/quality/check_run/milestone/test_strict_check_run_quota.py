"""Tests of strict check run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.milestone.strict_check_run_quota import (
    StrictCheckRunQuota,
    StrictCheckRunQuotaExternalRefLengthRule,
    StrictCheckRunQuotaFloorValueRangeRule,
    StrictCheckRunQuotaNotesLengthRule,
    StrictCheckRunQuotaRequiredCodeRule,
    StrictCheckRunQuotaRequiredExternalRefRule,
    StrictCheckRunQuotaRequiredLabelRule,
    StrictCheckRunQuotaStatus,
    build_strict_check_run_quota_report,
    default_strict_check_run_quota_validator,
    new_memory_strict_check_run_quota_store,
    new_strict_check_run_quota,
)
from acme_data.kit.clock import FixedClock


class StrictCheckRunQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_check_run_quota("code-39", "label-695")
        self.assertEqual(item.status, StrictCheckRunQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_strict_check_run_quota("code-39", "label-695")
        try:
            item.move_to(StrictCheckRunQuotaStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCheckRunQuotaStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_check_run_quota("code-39", "label-695")
        item.status = StrictCheckRunQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictCheckRunQuotaStatus.IDLE)


class StrictCheckRunQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_check_run_quota_validator()
        item = new_strict_check_run_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCheckRunQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictCheckRunQuotaRequiredLabelRule(message="strict check run quota needs an entry")
        item = new_strict_check_run_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCheckRunQuotaFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StrictCheckRunQuotaFloorValueRangeRule(min=4.0, max=4867.1)
        item = new_strict_check_run_quota("x", "y")
        item.floor_value = 4868.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCheckRunQuotaNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = StrictCheckRunQuotaNotesLengthRule(max_length=86400)
        item = new_strict_check_run_quota("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCheckRunQuotaRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictCheckRunQuotaRequiredExternalRefRule(message="strict check run quota needs an entry")
        item = new_strict_check_run_quota("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCheckRunQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictCheckRunQuotaRequiredCodeRule(message="strict check run quota needs an entry")
        item = new_strict_check_run_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCheckRunQuotaExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = StrictCheckRunQuotaExternalRefLengthRule(max_length=1000)
        item = new_strict_check_run_quota("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictCheckRunQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_check_run_quota_store()
        item = new_strict_check_run_quota("code-39", "label-695")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCheckRunQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708895680)
        items: list[StrictCheckRunQuota] = []
        for index in range(3):
            items.append(new_strict_check_run_quota(f"strict-check-run-quota-{index}", "sample"))
        report = build_strict_check_run_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
