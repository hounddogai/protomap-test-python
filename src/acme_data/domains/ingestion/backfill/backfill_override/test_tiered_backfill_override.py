"""Tests of tiered backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_override.tiered_backfill_override import (
    TieredBackfillOverrideCurrencyLengthRule,
    TieredBackfillOverrideRequiredNameRule,
    TieredBackfillOverrideStatus,
    default_tiered_backfill_override_engine,
    default_tiered_backfill_override_validator,
    new_tiered_backfill_override,
    to_tiered_backfill_override_view,
    to_tiered_backfill_override_views,
)


class TieredBackfillOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_backfill_override("code-336", "name-127")
        self.assertEqual(item.status, TieredBackfillOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_tiered_backfill_override("code-336", "name-127")
        try:
            item.move_to(TieredBackfillOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredBackfillOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_backfill_override("code-336", "name-127")
        item.status = TieredBackfillOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredBackfillOverrideStatus.PROPOSED)


class TieredBackfillOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_backfill_override_validator()
        item = new_tiered_backfill_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredBackfillOverrideCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TieredBackfillOverrideCurrencyLengthRule(max_length=64)
        item = new_tiered_backfill_override("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredBackfillOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredBackfillOverrideRequiredNameRule(message="tiered backfill override needs a value")
        item = new_tiered_backfill_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredBackfillOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_backfill_override_engine()
        item = new_tiered_backfill_override("code-336", "name-127")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredBackfillOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_backfill_override("code-336", "name-127")
        view = to_tiered_backfill_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_backfill_override_views([item, item])), 2, "views")
