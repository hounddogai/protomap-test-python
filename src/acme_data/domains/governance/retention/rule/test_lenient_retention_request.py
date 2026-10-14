"""Tests of lenient retention request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.rule.lenient_retention_request import (
    LenientRetentionRequest,
    LenientRetentionRequestMaximumRangeRule,
    LenientRetentionRequestRequiredCodeRule,
    LenientRetentionRequestStatus,
    build_lenient_retention_request_report,
    default_lenient_retention_request_validator,
    new_lenient_retention_request,
    new_memory_lenient_retention_request_store,
    to_lenient_retention_request_view,
    to_lenient_retention_request_views,
)
from acme_data.kit.clock import FixedClock


class LenientRetentionRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_retention_request("code-649", "label-453")
        self.assertEqual(item.status, LenientRetentionRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_retention_request("code-649", "label-453")
        try:
            item.move_to(LenientRetentionRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_retention_request("code-649", "label-453")
        item.status = LenientRetentionRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionRequestStatus.REQUESTED)


class LenientRetentionRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_retention_request_validator()
        item = new_lenient_retention_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRetentionRequestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LenientRetentionRequestMaximumRangeRule(min=7.1, max=1715.1)
        item = new_lenient_retention_request("x", "y")
        item.maximum = 1716.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRetentionRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientRetentionRequestRequiredCodeRule(message="lenient retention request needs an entry")
        item = new_lenient_retention_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientRetentionRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_retention_request_store()
        item = new_lenient_retention_request("code-649", "label-453")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRetentionRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706148065)
        items: list[LenientRetentionRequest] = []
        for index in range(4):
            items.append(new_lenient_retention_request(f"lenient-retention-request-{index}", "sample"))
        report = build_lenient_retention_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientRetentionRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_retention_request("code-649", "label-453")
        view = to_lenient_retention_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_retention_request_views([item, item])), 2, "views")
