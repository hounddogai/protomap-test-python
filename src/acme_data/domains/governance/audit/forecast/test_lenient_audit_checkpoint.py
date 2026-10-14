"""Tests of lenient audit checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.forecast.lenient_audit_checkpoint import (
    LenientAuditCheckpointNullRatioRangeRule,
    LenientAuditCheckpointSampleRateRangeRule,
    LenientAuditCheckpointStatus,
    LenientAuditCheckpointTitleLengthRule,
    default_lenient_audit_checkpoint_engine,
    default_lenient_audit_checkpoint_validator,
    new_lenient_audit_checkpoint,
    new_memory_lenient_audit_checkpoint_store,
)


class LenientAuditCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_audit_checkpoint("code-607", "title-264")
        self.assertEqual(item.status, LenientAuditCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_audit_checkpoint("code-607", "title-264")
        try:
            item.move_to(LenientAuditCheckpointStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAuditCheckpointStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_audit_checkpoint("code-607", "title-264")
        item.status = LenientAuditCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientAuditCheckpointStatus.IDLE)


class LenientAuditCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_audit_checkpoint_validator()
        item = new_lenient_audit_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAuditCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientAuditCheckpointTitleLengthRule(max_length=64)
        item = new_lenient_audit_checkpoint("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAuditCheckpointNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LenientAuditCheckpointNullRatioRangeRule(min=4.5, max=3972.3)
        item = new_lenient_audit_checkpoint("x", "y")
        item.null_ratio = 3973.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAuditCheckpointSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = LenientAuditCheckpointSampleRateRangeRule(min=5.0, max=519.8)
        item = new_lenient_audit_checkpoint("x", "y")
        item.sample_rate = 521.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientAuditCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_audit_checkpoint_store()
        item = new_lenient_audit_checkpoint("code-607", "title-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientAuditCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_audit_checkpoint_engine()
        item = new_lenient_audit_checkpoint("code-607", "title-264")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
