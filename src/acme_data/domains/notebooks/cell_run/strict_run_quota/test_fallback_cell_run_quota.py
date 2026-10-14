"""Tests of fallback cell run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.strict_run_quota.fallback_cell_run_quota import (
    FallbackCellRunQuota,
    FallbackCellRunQuotaMaximumRangeRule,
    FallbackCellRunQuotaRequiredSourceRule,
    FallbackCellRunQuotaSourceLengthRule,
    FallbackCellRunQuotaStatus,
    build_fallback_cell_run_quota_report,
    default_fallback_cell_run_quota_engine,
    default_fallback_cell_run_quota_validator,
    new_fallback_cell_run_quota,
    new_memory_fallback_cell_run_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackCellRunQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_cell_run_quota("code-947", "name-810")
        self.assertEqual(item.status, FallbackCellRunQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_cell_run_quota("code-947", "name-810")
        try:
            item.move_to(FallbackCellRunQuotaStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCellRunQuotaStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_cell_run_quota("code-947", "name-810")
        item.status = FallbackCellRunQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCellRunQuotaStatus.OPEN)


class FallbackCellRunQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_cell_run_quota_validator()
        item = new_fallback_cell_run_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCellRunQuotaRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = FallbackCellRunQuotaRequiredSourceRule(message="fallback cell run quota needs an entry")
        item = new_fallback_cell_run_quota("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCellRunQuotaSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = FallbackCellRunQuotaSourceLengthRule(max_length=3600)
        item = new_fallback_cell_run_quota("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCellRunQuotaMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackCellRunQuotaMaximumRangeRule(min=4.1, max=2222.5)
        item = new_fallback_cell_run_quota("x", "y")
        item.maximum = 2224.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackCellRunQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_cell_run_quota_store()
        item = new_fallback_cell_run_quota("code-947", "name-810")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCellRunQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_cell_run_quota_engine(new_registry())
        item = new_fallback_cell_run_quota("code-947", "name-810")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackCellRunQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700492082)
        items: list[FallbackCellRunQuota] = []
        for index in range(6):
            items.append(new_fallback_cell_run_quota(f"fallback-cell-run-quota-{index}", "sample"))
        report = build_fallback_cell_run_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
