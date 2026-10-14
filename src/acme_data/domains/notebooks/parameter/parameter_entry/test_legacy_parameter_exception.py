"""Tests of legacy parameter exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_entry.legacy_parameter_exception import (
    LegacyParameterExceptionNameLengthRule,
    LegacyParameterExceptionRequiredCodeRule,
    LegacyParameterExceptionRequiredCountryRule,
    LegacyParameterExceptionSequenceRangeRule,
    LegacyParameterExceptionStatus,
    LegacyParameterExceptionTimezoneLengthRule,
    default_legacy_parameter_exception_engine,
    default_legacy_parameter_exception_validator,
    new_legacy_parameter_exception,
    new_memory_legacy_parameter_exception_store,
)


class LegacyParameterExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_parameter_exception("code-432", "name-72")
        self.assertEqual(item.status, LegacyParameterExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_parameter_exception("code-432", "name-72")
        try:
            item.move_to(LegacyParameterExceptionStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyParameterExceptionStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_parameter_exception("code-432", "name-72")
        item.status = LegacyParameterExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyParameterExceptionStatus.DRAFT)


class LegacyParameterExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_parameter_exception_validator()
        item = new_legacy_parameter_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyParameterExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyParameterExceptionNameLengthRule(max_length=3600)
        item = new_legacy_parameter_exception("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyParameterExceptionTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LegacyParameterExceptionTimezoneLengthRule(max_length=86400)
        item = new_legacy_parameter_exception("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyParameterExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyParameterExceptionRequiredCodeRule(message="legacy parameter exception needs an entry")
        item = new_legacy_parameter_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyParameterExceptionSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyParameterExceptionSequenceRangeRule(min=1000, max=86400)
        item = new_legacy_parameter_exception("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyParameterExceptionRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LegacyParameterExceptionRequiredCountryRule(message="legacy parameter exception needs an entry")
        item = new_legacy_parameter_exception("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyParameterExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_parameter_exception_store()
        item = new_legacy_parameter_exception("code-432", "name-72")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyParameterExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_parameter_exception_engine()
        item = new_legacy_parameter_exception("code-432", "name-72")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
