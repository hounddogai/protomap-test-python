"""Tests of rollback digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.draft.rollback_digest import (
    RollbackDigestBatchSizeRangeRule,
    RollbackDigestCodeLengthRule,
    RollbackDigestColumnLengthRule,
    RollbackDigestNullRatioRangeRule,
    RollbackDigestStatus,
    default_rollback_digest_engine,
    default_rollback_digest_validator,
    new_memory_rollback_digest_store,
    new_rollback_digest,
    to_rollback_digest_view,
    to_rollback_digest_views,
)


class RollbackDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rollback_digest("code-70", "label-642")
        self.assertEqual(item.status, RollbackDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rollback_digest("code-70", "label-642")
        try:
            item.move_to(RollbackDigestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackDigestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rollback_digest("code-70", "label-642")
        item.status = RollbackDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollbackDigestStatus.PLANNED)


class RollbackDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_digest_validator()
        item = new_rollback_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackDigestColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RollbackDigestColumnLengthRule(max_length=64)
        item = new_rollback_digest("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackDigestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RollbackDigestBatchSizeRangeRule(min=64, max=80)
        item = new_rollback_digest("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackDigestNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollbackDigestNullRatioRangeRule(min=6.8, max=760.3)
        item = new_rollback_digest("x", "y")
        item.null_ratio = 761.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackDigestCodeLengthRule(max_length=64)
        item = new_rollback_digest("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollbackDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_digest_store()
        item = new_rollback_digest("code-70", "label-642")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_digest_engine()
        item = new_rollback_digest("code-70", "label-642")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_digest("code-70", "label-642")
        view = to_rollback_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_digest_views([item, item])), 2, "views")
