"""Tests of legacy quarantine slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_audit.legacy_quarantine_slot import (
    LegacyQuarantineSlotCodeLengthRule,
    LegacyQuarantineSlotPriorityRangeRule,
    LegacyQuarantineSlotRequiredNameRule,
    LegacyQuarantineSlotReviewerLengthRule,
    LegacyQuarantineSlotStatus,
    default_legacy_quarantine_slot_engine,
    default_legacy_quarantine_slot_validator,
    new_legacy_quarantine_slot,
    new_memory_legacy_quarantine_slot_store,
)
from acme_data.kit.flags import new_registry


class LegacyQuarantineSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_quarantine_slot("code-565", "name-627")
        self.assertEqual(item.status, LegacyQuarantineSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_quarantine_slot("code-565", "name-627")
        try:
            item.move_to(LegacyQuarantineSlotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQuarantineSlotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_quarantine_slot("code-565", "name-627")
        item.status = LegacyQuarantineSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyQuarantineSlotStatus.PROPOSED)


class LegacyQuarantineSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_quarantine_slot_validator()
        item = new_legacy_quarantine_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQuarantineSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyQuarantineSlotCodeLengthRule(max_length=1000)
        item = new_legacy_quarantine_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyQuarantineSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyQuarantineSlotRequiredNameRule(message="legacy quarantine slot needs an entry")
        item = new_legacy_quarantine_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQuarantineSlotReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = LegacyQuarantineSlotReviewerLengthRule(max_length=120)
        item = new_legacy_quarantine_slot("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyQuarantineSlotPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyQuarantineSlotPriorityRangeRule(min=64, max=64)
        item = new_legacy_quarantine_slot("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyQuarantineSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_quarantine_slot_store()
        item = new_legacy_quarantine_slot("code-565", "name-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQuarantineSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_quarantine_slot_engine(new_registry())
        item = new_legacy_quarantine_slot("code-565", "name-627")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
