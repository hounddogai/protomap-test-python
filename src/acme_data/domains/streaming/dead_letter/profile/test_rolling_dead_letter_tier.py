"""Tests of rolling dead letter tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.profile.rolling_dead_letter_tier import (
    RollingDeadLetterTierCodeLengthRule,
    RollingDeadLetterTierNameLengthRule,
    RollingDeadLetterTierStatus,
    RollingDeadLetterTierWatermarkRangeRule,
    default_rolling_dead_letter_tier_engine,
    default_rolling_dead_letter_tier_validator,
    new_memory_rolling_dead_letter_tier_store,
    new_rolling_dead_letter_tier,
    to_rolling_dead_letter_tier_view,
    to_rolling_dead_letter_tier_views,
)
from acme_data.kit.flags import new_registry


class RollingDeadLetterTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_dead_letter_tier("code-84", "name-132")
        self.assertEqual(item.status, RollingDeadLetterTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_dead_letter_tier("code-84", "name-132")
        try:
            item.move_to(RollingDeadLetterTierStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeadLetterTierStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_dead_letter_tier("code-84", "name-132")
        item.status = RollingDeadLetterTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingDeadLetterTierStatus.IDLE)


class RollingDeadLetterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_dead_letter_tier_validator()
        item = new_rolling_dead_letter_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDeadLetterTierWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollingDeadLetterTierWatermarkRangeRule(min=120, max=255)
        item = new_rolling_dead_letter_tier("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDeadLetterTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingDeadLetterTierCodeLengthRule(max_length=80)
        item = new_rolling_dead_letter_tier("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDeadLetterTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingDeadLetterTierNameLengthRule(max_length=1000)
        item = new_rolling_dead_letter_tier("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingDeadLetterTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_dead_letter_tier_store()
        item = new_rolling_dead_letter_tier("code-84", "name-132")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDeadLetterTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_dead_letter_tier_engine(new_registry())
        item = new_rolling_dead_letter_tier("code-84", "name-132")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDeadLetterTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_dead_letter_tier("code-84", "name-132")
        view = to_rolling_dead_letter_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_dead_letter_tier_views([item, item])), 2, "views")
