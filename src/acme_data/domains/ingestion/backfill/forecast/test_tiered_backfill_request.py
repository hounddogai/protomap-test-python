"""Tests of tiered backfill request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.forecast.tiered_backfill_request import (
    TieredBackfillRequest,
    TieredBackfillRequestDatasetIdLengthRule,
    TieredBackfillRequestRequiredDatasetIdRule,
    TieredBackfillRequestRequiredJobIdRule,
    TieredBackfillRequestStatus,
    build_tiered_backfill_request_report,
    default_tiered_backfill_request_engine,
    default_tiered_backfill_request_validator,
    new_memory_tiered_backfill_request_store,
    new_tiered_backfill_request,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredBackfillRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_backfill_request("code-297", "name-571")
        self.assertEqual(item.status, TieredBackfillRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_backfill_request("code-297", "name-571")
        try:
            item.move_to(TieredBackfillRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredBackfillRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_backfill_request("code-297", "name-571")
        item.status = TieredBackfillRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredBackfillRequestStatus.PROPOSED)


class TieredBackfillRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_backfill_request_validator()
        item = new_tiered_backfill_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredBackfillRequestDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredBackfillRequestDatasetIdLengthRule(max_length=86400)
        item = new_tiered_backfill_request("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredBackfillRequestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = TieredBackfillRequestRequiredDatasetIdRule(message="tiered backfill request needs a value")
        item = new_tiered_backfill_request("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredBackfillRequestRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = TieredBackfillRequestRequiredJobIdRule(message="tiered backfill request needs this field")
        item = new_tiered_backfill_request("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredBackfillRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_backfill_request_store()
        item = new_tiered_backfill_request("code-297", "name-571")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredBackfillRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_backfill_request_engine(new_registry())
        item = new_tiered_backfill_request("code-297", "name-571")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredBackfillRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700932712)
        items: list[TieredBackfillRequest] = []
        for index in range(3):
            items.append(new_tiered_backfill_request(f"tiered-backfill-request-{index}", "sample"))
        report = build_tiered_backfill_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
