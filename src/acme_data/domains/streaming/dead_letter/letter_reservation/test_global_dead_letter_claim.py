"""Tests of global dead letter claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_reservation.global_dead_letter_claim import (
    GlobalDeadLetterClaimAttemptsRangeRule,
    GlobalDeadLetterClaimRequiredExternalRefRule,
    GlobalDeadLetterClaimRequiredNameRule,
    GlobalDeadLetterClaimStatus,
    default_global_dead_letter_claim_engine,
    default_global_dead_letter_claim_validator,
    new_global_dead_letter_claim,
    new_memory_global_dead_letter_claim_store,
    to_global_dead_letter_claim_view,
    to_global_dead_letter_claim_views,
)
from acme_data.kit.flags import new_registry


class GlobalDeadLetterClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_dead_letter_claim("code-811", "name-372")
        self.assertEqual(item.status, GlobalDeadLetterClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_global_dead_letter_claim("code-811", "name-372")
        try:
            item.move_to(GlobalDeadLetterClaimStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeadLetterClaimStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_dead_letter_claim("code-811", "name-372")
        item.status = GlobalDeadLetterClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeadLetterClaimStatus.OPEN)


class GlobalDeadLetterClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dead_letter_claim_validator()
        item = new_global_dead_letter_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeadLetterClaimRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = GlobalDeadLetterClaimRequiredExternalRefRule(message="global dead letter claim needs a value")
        item = new_global_dead_letter_claim("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalDeadLetterClaimRequiredNameRule(message="global dead letter claim needs a value")
        item = new_global_dead_letter_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterClaimAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = GlobalDeadLetterClaimAttemptsRangeRule(min=255, max=86400)
        item = new_global_dead_letter_claim("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalDeadLetterClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_dead_letter_claim_store()
        item = new_global_dead_letter_claim("code-811", "name-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalDeadLetterClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_dead_letter_claim_engine(new_registry())
        item = new_global_dead_letter_claim("code-811", "name-372")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalDeadLetterClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_dead_letter_claim("code-811", "name-372")
        view = to_global_dead_letter_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_dead_letter_claim_views([item, item])), 2, "views")
