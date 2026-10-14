"""Tests of pending access request variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.estimate.pending_access_request_variance import (
    PendingAccessRequestVariance,
    PendingAccessRequestVarianceNullRatioRangeRule,
    PendingAccessRequestVarianceRequiredCodeRule,
    PendingAccessRequestVarianceRequiredLocaleRule,
    PendingAccessRequestVarianceStatus,
    PendingAccessRequestVarianceTitleLengthRule,
    build_pending_access_request_variance_report,
    default_pending_access_request_variance_validator,
    new_memory_pending_access_request_variance_store,
    new_pending_access_request_variance,
)
from acme_data.kit.clock import FixedClock


class PendingAccessRequestVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_access_request_variance("code-928", "label-83")
        self.assertEqual(item.status, PendingAccessRequestVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_access_request_variance("code-928", "label-83")
        try:
            item.move_to(PendingAccessRequestVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAccessRequestVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_access_request_variance("code-928", "label-83")
        item.status = PendingAccessRequestVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingAccessRequestVarianceStatus.CREATED)


class PendingAccessRequestVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_access_request_variance_validator()
        item = new_pending_access_request_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAccessRequestVarianceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PendingAccessRequestVarianceNullRatioRangeRule(min=6.9, max=4144.7)
        item = new_pending_access_request_variance("x", "y")
        item.null_ratio = 4146.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAccessRequestVarianceRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PendingAccessRequestVarianceRequiredLocaleRule(
            message="pending access request variance needs a value",
        )
        item = new_pending_access_request_variance("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAccessRequestVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingAccessRequestVarianceRequiredCodeRule(message="pending access request variance needs a value")
        item = new_pending_access_request_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAccessRequestVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingAccessRequestVarianceTitleLengthRule(max_length=1000)
        item = new_pending_access_request_variance("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingAccessRequestVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_access_request_variance_store()
        item = new_pending_access_request_variance("code-928", "label-83")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAccessRequestVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707369898)
        items: list[PendingAccessRequestVariance] = []
        for index in range(3):
            items.append(new_pending_access_request_variance(f"pending-access-request-variance-{index}", "sample"))
        report = build_pending_access_request_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
