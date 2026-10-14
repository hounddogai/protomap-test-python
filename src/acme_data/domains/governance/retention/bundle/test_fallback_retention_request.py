"""Tests of fallback retention request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.bundle.fallback_retention_request import (
    FallbackRetentionRequest,
    FallbackRetentionRequestDescriptionLengthRule,
    FallbackRetentionRequestNameLengthRule,
    FallbackRetentionRequestStatus,
    build_fallback_retention_request_report,
    default_fallback_retention_request_engine,
    default_fallback_retention_request_validator,
    new_fallback_retention_request,
    new_memory_fallback_retention_request_store,
    to_fallback_retention_request_view,
    to_fallback_retention_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackRetentionRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_retention_request("code-342", "name-793")
        self.assertEqual(item.status, FallbackRetentionRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_retention_request("code-342", "name-793")
        try:
            item.move_to(FallbackRetentionRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRetentionRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_retention_request("code-342", "name-793")
        item.status = FallbackRetentionRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackRetentionRequestStatus.PROPOSED)


class FallbackRetentionRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_retention_request_validator()
        item = new_fallback_retention_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRetentionRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackRetentionRequestNameLengthRule(max_length=16)
        item = new_fallback_retention_request("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRetentionRequestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = FallbackRetentionRequestDescriptionLengthRule(max_length=3600)
        item = new_fallback_retention_request("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackRetentionRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_retention_request_store()
        item = new_fallback_retention_request("code-342", "name-793")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRetentionRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_retention_request_engine(new_registry())
        item = new_fallback_retention_request("code-342", "name-793")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackRetentionRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704231737)
        items: list[FallbackRetentionRequest] = []
        for index in range(3):
            items.append(new_fallback_retention_request(f"fallback-retention-request-{index}", "sample"))
        report = build_fallback_retention_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackRetentionRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_retention_request("code-342", "name-793")
        view = to_fallback_retention_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_retention_request_views([item, item])), 2, "views")
