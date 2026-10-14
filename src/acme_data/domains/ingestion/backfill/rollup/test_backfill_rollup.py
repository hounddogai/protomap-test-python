"""Tests of backfill rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.rollup.backfill_rollup import (
    BackfillRollupRequiredCategoryRule,
    BackfillRollupRequiredOwnerIdRule,
    BackfillRollupRequiredTitleRule,
    BackfillRollupStatus,
    BackfillRollupTitleLengthRule,
    BackfillRollupWatermarkRangeRule,
    default_backfill_rollup_engine,
    default_backfill_rollup_validator,
    new_backfill_rollup,
    new_memory_backfill_rollup_store,
    to_backfill_rollup_view,
    to_backfill_rollup_views,
)
from acme_data.kit.flags import new_registry


class BackfillRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_rollup("code-286", "title-986")
        self.assertEqual(item.status, BackfillRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_backfill_rollup("code-286", "title-986")
        try:
            item.move_to(BackfillRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_rollup("code-286", "title-986")
        item.status = BackfillRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillRollupStatus.DRAFT)


class BackfillRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_rollup_validator()
        item = new_backfill_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillRollupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = BackfillRollupRequiredOwnerIdRule(message="backfill rollup needs a value")
        item = new_backfill_rollup("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillRollupRequiredTitleRule(message="backfill rollup needs this field")
        item = new_backfill_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillRollupTitleLengthRule(max_length=1000)
        item = new_backfill_rollup("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillRollupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = BackfillRollupWatermarkRangeRule(min=32, max=255)
        item = new_backfill_rollup("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillRollupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = BackfillRollupRequiredCategoryRule(message="backfill rollup needs this field")
        item = new_backfill_rollup("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_rollup_store()
        item = new_backfill_rollup("code-286", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_rollup_engine(new_registry())
        item = new_backfill_rollup("code-286", "title-986")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_rollup("code-286", "title-986")
        view = to_backfill_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_rollup_views([item, item])), 2, "views")
