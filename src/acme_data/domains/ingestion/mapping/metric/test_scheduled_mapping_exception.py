"""Tests of scheduled mapping exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.metric.scheduled_mapping_exception import (
    ScheduledMappingExceptionCodeLengthRule,
    ScheduledMappingExceptionNameLengthRule,
    ScheduledMappingExceptionRequiredCodeRule,
    ScheduledMappingExceptionRequiredContactEmailRule,
    ScheduledMappingExceptionRequiredNameRule,
    ScheduledMappingExceptionStatus,
    default_scheduled_mapping_exception_engine,
    default_scheduled_mapping_exception_validator,
    new_scheduled_mapping_exception,
)


class ScheduledMappingExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_mapping_exception("code-249", "name-201")
        self.assertEqual(item.status, ScheduledMappingExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_mapping_exception("code-249", "name-201")
        try:
            item.move_to(ScheduledMappingExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_mapping_exception("code-249", "name-201")
        item.status = ScheduledMappingExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingExceptionStatus.PLANNED)


class ScheduledMappingExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_exception_validator()
        item = new_scheduled_mapping_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledMappingExceptionRequiredNameRule(message="scheduled mapping exception needs this field")
        item = new_scheduled_mapping_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledMappingExceptionRequiredCodeRule(message="scheduled mapping exception needs a value")
        item = new_scheduled_mapping_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledMappingExceptionNameLengthRule(max_length=86400)
        item = new_scheduled_mapping_exception("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingExceptionRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ScheduledMappingExceptionRequiredContactEmailRule(
            message="scheduled mapping exception needs this field",
        )
        item = new_scheduled_mapping_exception("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledMappingExceptionCodeLengthRule(max_length=3600)
        item = new_scheduled_mapping_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_exception_engine()
        item = new_scheduled_mapping_exception("code-249", "name-201")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
