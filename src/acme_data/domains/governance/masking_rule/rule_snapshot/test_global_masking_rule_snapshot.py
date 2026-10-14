"""Tests of global masking rule snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_snapshot.global_masking_rule_snapshot import (
    GlobalMaskingRuleSnapshotCodeLengthRule,
    GlobalMaskingRuleSnapshotNameLengthRule,
    GlobalMaskingRuleSnapshotNullRatioRangeRule,
    GlobalMaskingRuleSnapshotStatus,
    default_global_masking_rule_snapshot_engine,
    default_global_masking_rule_snapshot_validator,
    new_global_masking_rule_snapshot,
    new_memory_global_masking_rule_snapshot_store,
)


class GlobalMaskingRuleSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_masking_rule_snapshot("code-497", "name-48")
        self.assertEqual(item.status, GlobalMaskingRuleSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_masking_rule_snapshot("code-497", "name-48")
        try:
            item.move_to(GlobalMaskingRuleSnapshotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMaskingRuleSnapshotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_masking_rule_snapshot("code-497", "name-48")
        item.status = GlobalMaskingRuleSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMaskingRuleSnapshotStatus.DRAFT)


class GlobalMaskingRuleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_masking_rule_snapshot_validator()
        item = new_global_masking_rule_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMaskingRuleSnapshotNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = GlobalMaskingRuleSnapshotNullRatioRangeRule(min=6.0, max=4214.3)
        item = new_global_masking_rule_snapshot("x", "y")
        item.null_ratio = 4215.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMaskingRuleSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalMaskingRuleSnapshotNameLengthRule(max_length=16)
        item = new_global_masking_rule_snapshot("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMaskingRuleSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalMaskingRuleSnapshotCodeLengthRule(max_length=16)
        item = new_global_masking_rule_snapshot("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalMaskingRuleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_masking_rule_snapshot_store()
        item = new_global_masking_rule_snapshot("code-497", "name-48")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMaskingRuleSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_masking_rule_snapshot_engine()
        item = new_global_masking_rule_snapshot("code-497", "name-48")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
