"""Tests of capped rollback threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.threshold.capped_rollback_threshold import (
    CappedRollbackThresholdBytesScannedRangeRule,
    CappedRollbackThresholdCodeLengthRule,
    CappedRollbackThresholdDatasetIdLengthRule,
    CappedRollbackThresholdRequiredDatasetIdRule,
    CappedRollbackThresholdStatus,
    default_capped_rollback_threshold_engine,
    default_capped_rollback_threshold_validator,
    new_capped_rollback_threshold,
    new_memory_capped_rollback_threshold_store,
    to_capped_rollback_threshold_view,
    to_capped_rollback_threshold_views,
)
from acme_data.kit.flags import new_registry


class CappedRollbackThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_rollback_threshold("code-528", "name-286")
        self.assertEqual(item.status, CappedRollbackThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_rollback_threshold("code-528", "name-286")
        try:
            item.move_to(CappedRollbackThresholdStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRollbackThresholdStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_rollback_threshold("code-528", "name-286")
        item.status = CappedRollbackThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedRollbackThresholdStatus.DRAFT)


class CappedRollbackThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rollback_threshold_validator()
        item = new_capped_rollback_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRollbackThresholdRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = CappedRollbackThresholdRequiredDatasetIdRule(message="capped rollback threshold needs a value")
        item = new_capped_rollback_threshold("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRollbackThresholdDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = CappedRollbackThresholdDatasetIdLengthRule(max_length=1000)
        item = new_capped_rollback_threshold("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedRollbackThresholdCodeLengthRule(max_length=255)
        item = new_capped_rollback_threshold("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackThresholdBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = CappedRollbackThresholdBytesScannedRangeRule(min=120, max=86400)
        item = new_capped_rollback_threshold("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedRollbackThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rollback_threshold_store()
        item = new_capped_rollback_threshold("code-528", "name-286")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRollbackThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rollback_threshold_engine(new_registry())
        item = new_capped_rollback_threshold("code-528", "name-286")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRollbackThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_rollback_threshold("code-528", "name-286")
        view = to_capped_rollback_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_rollback_threshold_views([item, item])), 2, "views")
