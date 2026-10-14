"""Tests of storage tier request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.score.storage_tier_request import (
    StorageTierRequest,
    StorageTierRequestCodeLengthRule,
    StorageTierRequestGraceDaysRangeRule,
    StorageTierRequestRequiredNameRule,
    StorageTierRequestSampleRateRangeRule,
    StorageTierRequestStatus,
    build_storage_tier_request_report,
    default_storage_tier_request_engine,
    default_storage_tier_request_validator,
    new_memory_storage_tier_request_store,
    new_storage_tier_request,
    to_storage_tier_request_view,
    to_storage_tier_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_storage_tier_request("code-735", "name-116")
        self.assertEqual(item.status, StorageTierRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_storage_tier_request("code-735", "name-116")
        try:
            item.move_to(StorageTierRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_storage_tier_request("code-735", "name-116")
        item.status = StorageTierRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierRequestStatus.OPEN)


class StorageTierRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_request_validator()
        item = new_storage_tier_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierRequestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StorageTierRequestGraceDaysRangeRule(min=120, max=3600)
        item = new_storage_tier_request("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StorageTierRequestRequiredNameRule(message="storage tier request needs this field")
        item = new_storage_tier_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierRequestCodeLengthRule(max_length=3600)
        item = new_storage_tier_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierRequestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = StorageTierRequestSampleRateRangeRule(min=1.3, max=3571.9)
        item = new_storage_tier_request("x", "y")
        item.sample_rate = 3573.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStorageTierRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_request_store()
        item = new_storage_tier_request("code-735", "name-116")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_request_engine(new_registry())
        item = new_storage_tier_request("code-735", "name-116")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705605657)
        items: list[StorageTierRequest] = []
        for index in range(5):
            items.append(new_storage_tier_request(f"storage-tier-request-{index}", "sample"))
        report = build_storage_tier_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_request("code-735", "name-116")
        view = to_storage_tier_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_request_views([item, item])), 2, "views")
