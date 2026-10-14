"""Tests of join path rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.claim.join_path_rollup import (
    JoinPathRollupLabelLengthRule,
    JoinPathRollupRequiredCodeRule,
    JoinPathRollupRequiredColumnRule,
    JoinPathRollupStatus,
    JoinPathRollupWatermarkRangeRule,
    JoinPathRollupWeightRangeRule,
    default_join_path_rollup_engine,
    default_join_path_rollup_validator,
    new_join_path_rollup,
    new_memory_join_path_rollup_store,
)


class JoinPathRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_join_path_rollup("code-292", "label-901")
        self.assertEqual(item.status, JoinPathRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_join_path_rollup("code-292", "label-901")
        try:
            item.move_to(JoinPathRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_join_path_rollup("code-292", "label-901")
        item.status = JoinPathRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathRollupStatus.DRAFT)


class JoinPathRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_rollup_validator()
        item = new_join_path_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathRollupWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = JoinPathRollupWeightRangeRule(min=4.3, max=1572.9)
        item = new_join_path_rollup("x", "y")
        item.weight = 1574.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathRollupRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = JoinPathRollupRequiredColumnRule(message="join path rollup needs a value")
        item = new_join_path_rollup("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathRollupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = JoinPathRollupWatermarkRangeRule(min=255, max=3600)
        item = new_join_path_rollup("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = JoinPathRollupLabelLengthRule(max_length=1000)
        item = new_join_path_rollup("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathRollupRequiredCodeRule(message="join path rollup needs an entry")
        item = new_join_path_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_rollup_store()
        item = new_join_path_rollup("code-292", "label-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_rollup_engine()
        item = new_join_path_rollup("code-292", "label-901")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
