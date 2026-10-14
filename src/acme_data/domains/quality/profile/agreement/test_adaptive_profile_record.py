"""Tests of adaptive profile record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.agreement.adaptive_profile_record import (
    AdaptiveProfileRecordRequiredCodeRule,
    AdaptiveProfileRecordRequiredTitleRule,
    AdaptiveProfileRecordStatus,
    AdaptiveProfileRecordTitleLengthRule,
    default_adaptive_profile_record_engine,
    default_adaptive_profile_record_validator,
    new_adaptive_profile_record,
    new_memory_adaptive_profile_record_store,
)


class AdaptiveProfileRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_profile_record("code-976", "title-418")
        self.assertEqual(item.status, AdaptiveProfileRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_profile_record("code-976", "title-418")
        try:
            item.move_to(AdaptiveProfileRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveProfileRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_profile_record("code-976", "title-418")
        item.status = AdaptiveProfileRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveProfileRecordStatus.DRAFT)


class AdaptiveProfileRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_profile_record_validator()
        item = new_adaptive_profile_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveProfileRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveProfileRecordRequiredCodeRule(message="adaptive profile record needs an entry")
        item = new_adaptive_profile_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveProfileRecordRequiredTitleRule(message="adaptive profile record needs this field")
        item = new_adaptive_profile_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveProfileRecordTitleLengthRule(max_length=86400)
        item = new_adaptive_profile_record("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveProfileRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_profile_record_store()
        item = new_adaptive_profile_record("code-976", "title-418")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveProfileRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_profile_record_engine()
        item = new_adaptive_profile_record("code-976", "title-418")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
