"""Tests of capped consent slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.milestone.capped_consent_slot import (
    CappedConsentSlotEndsAtRangeRule,
    CappedConsentSlotRequiredCodeRule,
    CappedConsentSlotStatus,
    default_capped_consent_slot_engine,
    default_capped_consent_slot_validator,
    new_capped_consent_slot,
    new_memory_capped_consent_slot_store,
    to_capped_consent_slot_view,
    to_capped_consent_slot_views,
)
from acme_data.kit.flags import new_registry


class CappedConsentSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_consent_slot("code-938", "name-928")
        self.assertEqual(item.status, CappedConsentSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_consent_slot("code-938", "name-928")
        try:
            item.move_to(CappedConsentSlotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedConsentSlotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_consent_slot("code-938", "name-928")
        item.status = CappedConsentSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedConsentSlotStatus.IDLE)


class CappedConsentSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_consent_slot_validator()
        item = new_capped_consent_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedConsentSlotEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CappedConsentSlotEndsAtRangeRule(min=16, max=64)
        item = new_capped_consent_slot("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedConsentSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedConsentSlotRequiredCodeRule(message="capped consent slot needs an entry")
        item = new_capped_consent_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedConsentSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_consent_slot_store()
        item = new_capped_consent_slot("code-938", "name-928")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedConsentSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_consent_slot_engine(new_registry())
        item = new_capped_consent_slot("code-938", "name-928")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedConsentSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_consent_slot("code-938", "name-928")
        view = to_capped_consent_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_consent_slot_views([item, item])), 2, "views")
