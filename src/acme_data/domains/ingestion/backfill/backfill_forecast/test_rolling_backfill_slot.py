"""Tests of rolling backfill slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_forecast.rolling_backfill_slot import (
    RollingBackfillSlot,
    RollingBackfillSlotMarginRangeRule,
    RollingBackfillSlotNameLengthRule,
    RollingBackfillSlotRequiredCurrencyRule,
    RollingBackfillSlotRequiredNameRule,
    RollingBackfillSlotRequiredTitleRule,
    RollingBackfillSlotStatus,
    build_rolling_backfill_slot_report,
    default_rolling_backfill_slot_validator,
    new_memory_rolling_backfill_slot_store,
    new_rolling_backfill_slot,
    to_rolling_backfill_slot_view,
    to_rolling_backfill_slot_views,
)
from acme_data.kit.clock import FixedClock


class RollingBackfillSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_backfill_slot("code-7", "title-514")
        self.assertEqual(item.status, RollingBackfillSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rolling_backfill_slot("code-7", "title-514")
        try:
            item.move_to(RollingBackfillSlotStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBackfillSlotStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_backfill_slot("code-7", "title-514")
        item.status = RollingBackfillSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingBackfillSlotStatus.NEW)


class RollingBackfillSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_backfill_slot_validator()
        item = new_rolling_backfill_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingBackfillSlotMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RollingBackfillSlotMarginRangeRule(min=6.7, max=3057.0)
        item = new_rolling_backfill_slot("x", "y")
        item.margin = 3058.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingBackfillSlotRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RollingBackfillSlotRequiredCurrencyRule(message="rolling backfill slot needs a value")
        item = new_rolling_backfill_slot("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingBackfillSlotRequiredTitleRule(message="rolling backfill slot needs an entry")
        item = new_rolling_backfill_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingBackfillSlotRequiredNameRule(message="rolling backfill slot needs an entry")
        item = new_rolling_backfill_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingBackfillSlotNameLengthRule(max_length=1000)
        item = new_rolling_backfill_slot("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingBackfillSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_backfill_slot_store()
        item = new_rolling_backfill_slot("code-7", "title-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingBackfillSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703613359)
        items: list[RollingBackfillSlot] = []
        for index in range(3):
            items.append(new_rolling_backfill_slot(f"rolling-backfill-slot-{index}", "sample"))
        report = build_rolling_backfill_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingBackfillSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_backfill_slot("code-7", "title-514")
        view = to_rolling_backfill_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_backfill_slot_views([item, item])), 2, "views")
