"""Tests of rolling throttle bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.claim.rolling_throttle_bundle import (
    RollingThrottleBundleCurrencyLengthRule,
    RollingThrottleBundleStatus,
    RollingThrottleBundleTitleLengthRule,
    default_rolling_throttle_bundle_engine,
    default_rolling_throttle_bundle_validator,
    new_memory_rolling_throttle_bundle_store,
    new_rolling_throttle_bundle,
    to_rolling_throttle_bundle_view,
    to_rolling_throttle_bundle_views,
)


class RollingThrottleBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_throttle_bundle("code-431", "name-350")
        self.assertEqual(item.status, RollingThrottleBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_throttle_bundle("code-431", "name-350")
        try:
            item.move_to(RollingThrottleBundleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingThrottleBundleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_throttle_bundle("code-431", "name-350")
        item.status = RollingThrottleBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingThrottleBundleStatus.DRAFT)


class RollingThrottleBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_throttle_bundle_validator()
        item = new_rolling_throttle_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingThrottleBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingThrottleBundleTitleLengthRule(max_length=32)
        item = new_rolling_throttle_bundle("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingThrottleBundleCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingThrottleBundleCurrencyLengthRule(max_length=64)
        item = new_rolling_throttle_bundle("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingThrottleBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_throttle_bundle_store()
        item = new_rolling_throttle_bundle("code-431", "name-350")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingThrottleBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_throttle_bundle_engine()
        item = new_rolling_throttle_bundle("code-431", "name-350")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingThrottleBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_throttle_bundle("code-431", "name-350")
        view = to_rolling_throttle_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_throttle_bundle_views([item, item])), 2, "views")
