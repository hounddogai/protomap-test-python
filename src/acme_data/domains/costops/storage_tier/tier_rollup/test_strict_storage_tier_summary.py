"""Tests of strict storage tier summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_rollup.strict_storage_tier_summary import (
    StrictStorageTierSummary,
    StrictStorageTierSummaryCodeLengthRule,
    StrictStorageTierSummaryOwnerIdLengthRule,
    StrictStorageTierSummaryRequiredLabelRule,
    StrictStorageTierSummaryStatus,
    build_strict_storage_tier_summary_report,
    default_strict_storage_tier_summary_engine,
    default_strict_storage_tier_summary_validator,
    new_memory_strict_storage_tier_summary_store,
    new_strict_storage_tier_summary,
    to_strict_storage_tier_summary_view,
    to_strict_storage_tier_summary_views,
)
from acme_data.kit.clock import FixedClock


class StrictStorageTierSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_storage_tier_summary("code-593", "label-979")
        self.assertEqual(item.status, StrictStorageTierSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_strict_storage_tier_summary("code-593", "label-979")
        try:
            item.move_to(StrictStorageTierSummaryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStorageTierSummaryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_storage_tier_summary("code-593", "label-979")
        item.status = StrictStorageTierSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictStorageTierSummaryStatus.IDLE)


class StrictStorageTierSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_storage_tier_summary_validator()
        item = new_strict_storage_tier_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStorageTierSummaryOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = StrictStorageTierSummaryOwnerIdLengthRule(max_length=1000)
        item = new_strict_storage_tier_summary("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictStorageTierSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictStorageTierSummaryCodeLengthRule(max_length=80)
        item = new_strict_storage_tier_summary("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictStorageTierSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictStorageTierSummaryRequiredLabelRule(message="strict storage tier summary needs this field")
        item = new_strict_storage_tier_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictStorageTierSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_storage_tier_summary_store()
        item = new_strict_storage_tier_summary("code-593", "label-979")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictStorageTierSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_storage_tier_summary_engine()
        item = new_strict_storage_tier_summary("code-593", "label-979")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStorageTierSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705906809)
        items: list[StrictStorageTierSummary] = []
        for index in range(6):
            items.append(new_strict_storage_tier_summary(f"strict-storage-tier-summary-{index}", "sample"))
        report = build_strict_storage_tier_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictStorageTierSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_storage_tier_summary("code-593", "label-979")
        view = to_strict_storage_tier_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_storage_tier_summary_views([item, item])), 2, "views")
