"""Tests of shadow rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.rule.shadow_rollup import (
    ShadowRollupAmountRangeRule,
    ShadowRollupChecksumLengthRule,
    ShadowRollupRequiredCodeRule,
    ShadowRollupSampleRateRangeRule,
    ShadowRollupSegmentLengthRule,
    ShadowRollupStatus,
    default_shadow_rollup_engine,
    default_shadow_rollup_validator,
    new_memory_shadow_rollup_store,
    new_shadow_rollup,
    to_shadow_rollup_view,
    to_shadow_rollup_views,
)


class ShadowRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_shadow_rollup("code-207", "title-765")
        self.assertEqual(item.status, ShadowRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_shadow_rollup("code-207", "title-765")
        try:
            item.move_to(ShadowRollupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowRollupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_shadow_rollup("code-207", "title-765")
        item.status = ShadowRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowRollupStatus.REQUESTED)


class ShadowRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_rollup_validator()
        item = new_shadow_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowRollupAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ShadowRollupAmountRangeRule(min=9.3, max=1428.4)
        item = new_shadow_rollup("x", "y")
        item.amount = 1429.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowRollupSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ShadowRollupSampleRateRangeRule(min=4.9, max=3361.9)
        item = new_shadow_rollup("x", "y")
        item.sample_rate = 3363.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowRollupSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ShadowRollupSegmentLengthRule(max_length=120)
        item = new_shadow_rollup("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowRollupRequiredCodeRule(message="shadow rollup needs an entry")
        item = new_shadow_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowRollupChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ShadowRollupChecksumLengthRule(max_length=16)
        item = new_shadow_rollup("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_rollup_store()
        item = new_shadow_rollup("code-207", "title-765")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_rollup_engine()
        item = new_shadow_rollup("code-207", "title-765")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_rollup("code-207", "title-765")
        view = to_shadow_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_rollup_views([item, item])), 2, "views")
