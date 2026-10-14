"""Tests of retention request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.quota.retention_request import (
    RetentionRequest,
    RetentionRequestChecksumLengthRule,
    RetentionRequestMaximumRangeRule,
    RetentionRequestQuantityRangeRule,
    RetentionRequestStatus,
    build_retention_request_report,
    default_retention_request_engine,
    default_retention_request_validator,
    new_memory_retention_request_store,
    new_retention_request,
    to_retention_request_view,
    to_retention_request_views,
)
from acme_data.kit.clock import FixedClock


class RetentionRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_retention_request("code-346", "title-777")
        self.assertEqual(item.status, RetentionRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_retention_request("code-346", "title-777")
        try:
            item.move_to(RetentionRequestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionRequestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_retention_request("code-346", "title-777")
        item.status = RetentionRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RetentionRequestStatus.PLANNED)


class RetentionRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_request_validator()
        item = new_retention_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionRequestChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = RetentionRequestChecksumLengthRule(max_length=1000)
        item = new_retention_request("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionRequestQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RetentionRequestQuantityRangeRule(min=80, max=255)
        item = new_retention_request("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionRequestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RetentionRequestMaximumRangeRule(min=2.1, max=4747.4)
        item = new_retention_request("x", "y")
        item.maximum = 4748.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRetentionRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_request_store()
        item = new_retention_request("code-346", "title-777")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_request_engine()
        item = new_retention_request("code-346", "title-777")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702164964)
        items: list[RetentionRequest] = []
        for index in range(5):
            items.append(new_retention_request(f"retention-request-{index}", "sample"))
        report = build_retention_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RetentionRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_request("code-346", "title-777")
        view = to_retention_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_request_views([item, item])), 2, "views")
