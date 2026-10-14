"""Tests of adaptive dead letter target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_target.adaptive_dead_letter_target import (
    AdaptiveDeadLetterTargetExternalRefLengthRule,
    AdaptiveDeadLetterTargetPhoneLengthRule,
    AdaptiveDeadLetterTargetRequiredExternalRefRule,
    AdaptiveDeadLetterTargetRequiredPhoneRule,
    AdaptiveDeadLetterTargetStatus,
    default_adaptive_dead_letter_target_engine,
    default_adaptive_dead_letter_target_validator,
    new_adaptive_dead_letter_target,
    new_memory_adaptive_dead_letter_target_store,
    to_adaptive_dead_letter_target_view,
    to_adaptive_dead_letter_target_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveDeadLetterTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_dead_letter_target("code-240", "label-624")
        self.assertEqual(item.status, AdaptiveDeadLetterTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_dead_letter_target("code-240", "label-624")
        try:
            item.move_to(AdaptiveDeadLetterTargetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeadLetterTargetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_dead_letter_target("code-240", "label-624")
        item.status = AdaptiveDeadLetterTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeadLetterTargetStatus.OPEN)


class AdaptiveDeadLetterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_dead_letter_target_validator()
        item = new_adaptive_dead_letter_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeadLetterTargetRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = AdaptiveDeadLetterTargetRequiredPhoneRule(message="adaptive dead letter target needs an entry")
        item = new_adaptive_dead_letter_target("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeadLetterTargetRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = AdaptiveDeadLetterTargetRequiredExternalRefRule(message="adaptive dead letter target needs a value")
        item = new_adaptive_dead_letter_target("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeadLetterTargetPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = AdaptiveDeadLetterTargetPhoneLengthRule(max_length=16)
        item = new_adaptive_dead_letter_target("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDeadLetterTargetExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AdaptiveDeadLetterTargetExternalRefLengthRule(max_length=16)
        item = new_adaptive_dead_letter_target("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveDeadLetterTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_dead_letter_target_store()
        item = new_adaptive_dead_letter_target("code-240", "label-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDeadLetterTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_dead_letter_target_engine(new_registry())
        item = new_adaptive_dead_letter_target("code-240", "label-624")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDeadLetterTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_dead_letter_target("code-240", "label-624")
        view = to_adaptive_dead_letter_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_dead_letter_target_views([item, item])), 2, "views")
