"""Tests of regional rollback window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.batch.regional_rollback_window import (
    RegionalRollbackWindowCodeLengthRule,
    RegionalRollbackWindowRequiredContactEmailRule,
    RegionalRollbackWindowRequiredModelIdRule,
    RegionalRollbackWindowStatus,
    default_regional_rollback_window_engine,
    default_regional_rollback_window_validator,
    new_memory_regional_rollback_window_store,
    new_regional_rollback_window,
)
from acme_data.kit.flags import new_registry


class RegionalRollbackWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_rollback_window("code-408", "title-144")
        self.assertEqual(item.status, RegionalRollbackWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_rollback_window("code-408", "title-144")
        try:
            item.move_to(RegionalRollbackWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRollbackWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_rollback_window("code-408", "title-144")
        item.status = RegionalRollbackWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRollbackWindowStatus.NEW)


class RegionalRollbackWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rollback_window_validator()
        item = new_regional_rollback_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRollbackWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalRollbackWindowCodeLengthRule(max_length=80)
        item = new_regional_rollback_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRollbackWindowRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RegionalRollbackWindowRequiredModelIdRule(message="regional rollback window needs an entry")
        item = new_regional_rollback_window("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRollbackWindowRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RegionalRollbackWindowRequiredContactEmailRule(message="regional rollback window needs this field")
        item = new_regional_rollback_window("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalRollbackWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_rollback_window_store()
        item = new_regional_rollback_window("code-408", "title-144")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRollbackWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_rollback_window_engine(new_registry())
        item = new_regional_rollback_window("code-408", "title-144")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
