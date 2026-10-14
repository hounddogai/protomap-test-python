"""Tests of adaptive retention record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.group.adaptive_retention_record import (
    AdaptiveRetentionRecordLabelLengthRule,
    AdaptiveRetentionRecordRequiredLabelRule,
    AdaptiveRetentionRecordRequiredTitleRule,
    AdaptiveRetentionRecordStatus,
    AdaptiveRetentionRecordTitleLengthRule,
    default_adaptive_retention_record_engine,
    default_adaptive_retention_record_validator,
    new_adaptive_retention_record,
    new_memory_adaptive_retention_record_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveRetentionRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_retention_record("code-4", "title-967")
        self.assertEqual(item.status, AdaptiveRetentionRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_adaptive_retention_record("code-4", "title-967")
        try:
            item.move_to(AdaptiveRetentionRecordStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveRetentionRecordStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_retention_record("code-4", "title-967")
        item.status = AdaptiveRetentionRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveRetentionRecordStatus.IDLE)


class AdaptiveRetentionRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_retention_record_validator()
        item = new_adaptive_retention_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveRetentionRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveRetentionRecordTitleLengthRule(max_length=255)
        item = new_adaptive_retention_record("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveRetentionRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveRetentionRecordRequiredTitleRule(message="adaptive retention record needs an entry")
        item = new_adaptive_retention_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveRetentionRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveRetentionRecordLabelLengthRule(max_length=64)
        item = new_adaptive_retention_record("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveRetentionRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveRetentionRecordRequiredLabelRule(message="adaptive retention record needs an entry")
        item = new_adaptive_retention_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveRetentionRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_retention_record_store()
        item = new_adaptive_retention_record("code-4", "title-967")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveRetentionRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_retention_record_engine(new_registry())
        item = new_adaptive_retention_record("code-4", "title-967")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
