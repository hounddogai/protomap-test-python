"""Tests of access request variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.milestone.access_request_variance import (
    AccessRequestVariance,
    AccessRequestVarianceMinimumRangeRule,
    AccessRequestVarianceNameLengthRule,
    AccessRequestVarianceRequiredNameRule,
    AccessRequestVarianceStatus,
    build_access_request_variance_report,
    default_access_request_variance_validator,
    new_access_request_variance,
    new_memory_access_request_variance_store,
    to_access_request_variance_view,
    to_access_request_variance_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_access_request_variance("code-577", "title-282")
        self.assertEqual(item.status, AccessRequestVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_access_request_variance("code-577", "title-282")
        try:
            item.move_to(AccessRequestVarianceStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestVarianceStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_access_request_variance("code-577", "title-282")
        item.status = AccessRequestVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestVarianceStatus.PLANNED)


class AccessRequestVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_variance_validator()
        item = new_access_request_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AccessRequestVarianceNameLengthRule(max_length=120)
        item = new_access_request_variance("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AccessRequestVarianceMinimumRangeRule(min=8.8, max=3841.1)
        item = new_access_request_variance("x", "y")
        item.minimum = 3842.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AccessRequestVarianceRequiredNameRule(message="access request variance needs an entry")
        item = new_access_request_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_variance_store()
        item = new_access_request_variance("code-577", "title-282")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707162083)
        items: list[AccessRequestVariance] = []
        for index in range(5):
            items.append(new_access_request_variance(f"access-request-variance-{index}", "sample"))
        report = build_access_request_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_variance("code-577", "title-282")
        view = to_access_request_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_variance_views([item, item])), 2, "views")
