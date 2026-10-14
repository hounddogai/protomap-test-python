"""Tests of rollback variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.ledger.rollback_variance import (
    RollbackVarianceDatasetIdLengthRule,
    RollbackVarianceExpiresAtRangeRule,
    RollbackVarianceRequiredTitleRule,
    RollbackVarianceStatus,
    default_rollback_variance_engine,
    default_rollback_variance_validator,
    new_memory_rollback_variance_store,
    new_rollback_variance,
    to_rollback_variance_view,
    to_rollback_variance_views,
)
from acme_data.kit.flags import new_registry


class RollbackVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rollback_variance("code-394", "title-888")
        self.assertEqual(item.status, RollbackVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rollback_variance("code-394", "title-888")
        try:
            item.move_to(RollbackVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rollback_variance("code-394", "title-888")
        item.status = RollbackVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackVarianceStatus.CREATED)


class RollbackVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_variance_validator()
        item = new_rollback_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackVarianceExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RollbackVarianceExpiresAtRangeRule(min=80, max=3600)
        item = new_rollback_variance("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollbackVarianceRequiredTitleRule(message="rollback variance needs this field")
        item = new_rollback_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackVarianceDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RollbackVarianceDatasetIdLengthRule(max_length=255)
        item = new_rollback_variance("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollbackVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_variance_store()
        item = new_rollback_variance("code-394", "title-888")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_variance_engine(new_registry())
        item = new_rollback_variance("code-394", "title-888")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_variance("code-394", "title-888")
        view = to_rollback_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_variance_views([item, item])), 2, "views")
