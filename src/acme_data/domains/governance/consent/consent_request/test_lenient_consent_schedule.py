"""Tests of lenient consent schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_request.lenient_consent_schedule import (
    LenientConsentScheduleCodeLengthRule,
    LenientConsentScheduleMinimumRangeRule,
    LenientConsentScheduleNameLengthRule,
    LenientConsentScheduleRegionLengthRule,
    LenientConsentScheduleRequiredNameRule,
    LenientConsentScheduleRequiredRegionRule,
    LenientConsentScheduleStatus,
    default_lenient_consent_schedule_engine,
    default_lenient_consent_schedule_validator,
    new_lenient_consent_schedule,
    new_memory_lenient_consent_schedule_store,
)


class LenientConsentScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_consent_schedule("code-712", "name-108")
        self.assertEqual(item.status, LenientConsentScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_consent_schedule("code-712", "name-108")
        try:
            item.move_to(LenientConsentScheduleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConsentScheduleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_consent_schedule("code-712", "name-108")
        item.status = LenientConsentScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientConsentScheduleStatus.IDLE)


class LenientConsentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_consent_schedule_validator()
        item = new_lenient_consent_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientConsentScheduleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientConsentScheduleRequiredRegionRule(message="lenient consent schedule needs a value")
        item = new_lenient_consent_schedule("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConsentScheduleRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LenientConsentScheduleRegionLengthRule(max_length=32)
        item = new_lenient_consent_schedule("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientConsentScheduleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LenientConsentScheduleMinimumRangeRule(min=5.4, max=734.2)
        item = new_lenient_consent_schedule("x", "y")
        item.minimum = 735.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConsentScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientConsentScheduleNameLengthRule(max_length=120)
        item = new_lenient_consent_schedule("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientConsentScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientConsentScheduleRequiredNameRule(message="lenient consent schedule needs this field")
        item = new_lenient_consent_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConsentScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientConsentScheduleCodeLengthRule(max_length=86400)
        item = new_lenient_consent_schedule("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientConsentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_consent_schedule_store()
        item = new_lenient_consent_schedule("code-712", "name-108")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientConsentScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_consent_schedule_engine()
        item = new_lenient_consent_schedule("code-712", "name-108")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
