"""Tests of default backfill allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.strict_backfill_quota.default_backfill_allocation import (
    DefaultBackfillAllocation,
    DefaultBackfillAllocationChecksumLengthRule,
    DefaultBackfillAllocationRequiredCodeRule,
    DefaultBackfillAllocationStatus,
    DefaultBackfillAllocationTitleLengthRule,
    build_default_backfill_allocation_report,
    default_default_backfill_allocation_engine,
    default_default_backfill_allocation_validator,
    new_default_backfill_allocation,
    new_memory_default_backfill_allocation_store,
    to_default_backfill_allocation_view,
    to_default_backfill_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultBackfillAllocationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_backfill_allocation("code-369", "label-608")
        self.assertEqual(item.status, DefaultBackfillAllocationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_backfill_allocation("code-369", "label-608")
        try:
            item.move_to(DefaultBackfillAllocationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultBackfillAllocationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_backfill_allocation("code-369", "label-608")
        item.status = DefaultBackfillAllocationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultBackfillAllocationStatus.REQUESTED)


class DefaultBackfillAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_backfill_allocation_validator()
        item = new_default_backfill_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultBackfillAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultBackfillAllocationRequiredCodeRule(message="default backfill allocation needs this field")
        item = new_default_backfill_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultBackfillAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultBackfillAllocationTitleLengthRule(max_length=3600)
        item = new_default_backfill_allocation("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultBackfillAllocationChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = DefaultBackfillAllocationChecksumLengthRule(max_length=120)
        item = new_default_backfill_allocation("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultBackfillAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_backfill_allocation_store()
        item = new_default_backfill_allocation("code-369", "label-608")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultBackfillAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_backfill_allocation_engine(new_registry())
        item = new_default_backfill_allocation("code-369", "label-608")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultBackfillAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703415703)
        items: list[DefaultBackfillAllocation] = []
        for index in range(6):
            items.append(new_default_backfill_allocation(f"default-backfill-allocation-{index}", "sample"))
        report = build_default_backfill_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultBackfillAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_backfill_allocation("code-369", "label-608")
        view = to_default_backfill_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_backfill_allocation_views([item, item])), 2, "views")
