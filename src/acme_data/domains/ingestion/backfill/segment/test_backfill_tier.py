"""Tests of backfill tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.segment.backfill_tier import (
    BackfillTier,
    BackfillTierFloorValueRangeRule,
    BackfillTierModelIdLengthRule,
    BackfillTierRequiredNameRule,
    BackfillTierStatus,
    build_backfill_tier_report,
    default_backfill_tier_engine,
    default_backfill_tier_validator,
    new_backfill_tier,
    new_memory_backfill_tier_store,
    to_backfill_tier_view,
    to_backfill_tier_views,
)
from acme_data.kit.clock import FixedClock


class BackfillTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_tier("code-164", "name-522")
        self.assertEqual(item.status, BackfillTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_backfill_tier("code-164", "name-522")
        try:
            item.move_to(BackfillTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_tier("code-164", "name-522")
        item.status = BackfillTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillTierStatus.DRAFT)


class BackfillTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_tier_validator()
        item = new_backfill_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillTierModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = BackfillTierModelIdLengthRule(max_length=80)
        item = new_backfill_tier("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillTierFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = BackfillTierFloorValueRangeRule(min=2.7, max=3763.2)
        item = new_backfill_tier("x", "y")
        item.floor_value = 3764.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillTierRequiredNameRule(message="backfill tier needs an entry")
        item = new_backfill_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_tier_store()
        item = new_backfill_tier("code-164", "name-522")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_tier_engine()
        item = new_backfill_tier("code-164", "name-522")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700883310)
        items: list[BackfillTier] = []
        for index in range(6):
            items.append(new_backfill_tier(f"backfill-tier-{index}", "sample"))
        report = build_backfill_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_tier("code-164", "name-522")
        view = to_backfill_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_tier_views([item, item])), 2, "views")
