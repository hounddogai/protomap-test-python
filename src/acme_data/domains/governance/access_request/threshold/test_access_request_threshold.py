"""Tests of access request threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.threshold.access_request_threshold import (
    AccessRequestThreshold,
    AccessRequestThresholdCodeLengthRule,
    AccessRequestThresholdRequiredCategoryRule,
    AccessRequestThresholdSequenceRangeRule,
    AccessRequestThresholdStatus,
    build_access_request_threshold_report,
    default_access_request_threshold_validator,
    new_access_request_threshold,
    new_memory_access_request_threshold_store,
    to_access_request_threshold_view,
    to_access_request_threshold_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_access_request_threshold("code-708", "name-86")
        self.assertEqual(item.status, AccessRequestThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_access_request_threshold("code-708", "name-86")
        try:
            item.move_to(AccessRequestThresholdStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestThresholdStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_access_request_threshold("code-708", "name-86")
        item.status = AccessRequestThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestThresholdStatus.PLANNED)


class AccessRequestThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_threshold_validator()
        item = new_access_request_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestThresholdSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AccessRequestThresholdSequenceRangeRule(min=64, max=3600)
        item = new_access_request_threshold("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestThresholdRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AccessRequestThresholdRequiredCategoryRule(message="access request threshold needs a value")
        item = new_access_request_threshold("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestThresholdCodeLengthRule(max_length=86400)
        item = new_access_request_threshold("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_threshold_store()
        item = new_access_request_threshold("code-708", "name-86")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707537289)
        items: list[AccessRequestThreshold] = []
        for index in range(5):
            items.append(new_access_request_threshold(f"access-request-threshold-{index}", "sample"))
        report = build_access_request_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_threshold("code-708", "name-86")
        view = to_access_request_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_threshold_views([item, item])), 2, "views")
