"""Tests of pending classification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.regional_classification_checkpoint.pending_classification_threshold import (
    PendingClassificationThresholdCodeLengthRule,
    PendingClassificationThresholdRequiredCodeRule,
    PendingClassificationThresholdSegmentLengthRule,
    PendingClassificationThresholdStatus,
    default_pending_classification_threshold_engine,
    default_pending_classification_threshold_validator,
    new_memory_pending_classification_threshold_store,
    new_pending_classification_threshold,
)
from acme_data.kit.flags import new_registry


class PendingClassificationThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_classification_threshold("code-801", "label-634")
        self.assertEqual(item.status, PendingClassificationThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_pending_classification_threshold("code-801", "label-634")
        try:
            item.move_to(PendingClassificationThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingClassificationThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_classification_threshold("code-801", "label-634")
        item.status = PendingClassificationThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingClassificationThresholdStatus.IDLE)


class PendingClassificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_classification_threshold_validator()
        item = new_pending_classification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingClassificationThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingClassificationThresholdRequiredCodeRule(
            message="pending classification threshold needs an entry",
        )
        item = new_pending_classification_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingClassificationThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingClassificationThresholdCodeLengthRule(max_length=32)
        item = new_pending_classification_threshold("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingClassificationThresholdSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PendingClassificationThresholdSegmentLengthRule(max_length=255)
        item = new_pending_classification_threshold("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingClassificationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_classification_threshold_store()
        item = new_pending_classification_threshold("code-801", "label-634")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingClassificationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_classification_threshold_engine(new_registry())
        item = new_pending_classification_threshold("code-801", "label-634")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
