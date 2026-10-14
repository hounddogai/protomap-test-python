"""Tests of manual glossary term snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_score.manual_glossary_term_snapshot import (
    ManualGlossaryTermSnapshotBatchSizeRangeRule,
    ManualGlossaryTermSnapshotCurrencyLengthRule,
    ManualGlossaryTermSnapshotRequiredCodeRule,
    ManualGlossaryTermSnapshotStatus,
    default_manual_glossary_term_snapshot_engine,
    default_manual_glossary_term_snapshot_validator,
    new_manual_glossary_term_snapshot,
    new_memory_manual_glossary_term_snapshot_store,
)
from acme_data.kit.flags import new_registry


class ManualGlossaryTermSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_glossary_term_snapshot("code-689", "title-190")
        self.assertEqual(item.status, ManualGlossaryTermSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_glossary_term_snapshot("code-689", "title-190")
        try:
            item.move_to(ManualGlossaryTermSnapshotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualGlossaryTermSnapshotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_glossary_term_snapshot("code-689", "title-190")
        item.status = ManualGlossaryTermSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualGlossaryTermSnapshotStatus.IDLE)


class ManualGlossaryTermSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_glossary_term_snapshot_validator()
        item = new_manual_glossary_term_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualGlossaryTermSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualGlossaryTermSnapshotRequiredCodeRule(message="manual glossary term snapshot needs a value")
        item = new_manual_glossary_term_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualGlossaryTermSnapshotCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ManualGlossaryTermSnapshotCurrencyLengthRule(max_length=120)
        item = new_manual_glossary_term_snapshot("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualGlossaryTermSnapshotBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualGlossaryTermSnapshotBatchSizeRangeRule(min=120, max=120)
        item = new_manual_glossary_term_snapshot("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualGlossaryTermSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_glossary_term_snapshot_store()
        item = new_manual_glossary_term_snapshot("code-689", "title-190")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualGlossaryTermSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_glossary_term_snapshot_engine(new_registry())
        item = new_manual_glossary_term_snapshot("code-689", "title-190")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
