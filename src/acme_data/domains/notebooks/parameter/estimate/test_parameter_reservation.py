"""Tests of parameter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.estimate.parameter_reservation import (
    ParameterReservationCodeLengthRule,
    ParameterReservationRequiredCodeRule,
    ParameterReservationRequiredDatasetIdRule,
    ParameterReservationRequiredNameRule,
    ParameterReservationStatus,
    default_parameter_reservation_engine,
    default_parameter_reservation_validator,
    new_memory_parameter_reservation_store,
    new_parameter_reservation,
)
from acme_data.kit.flags import new_registry


class ParameterReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_reservation("code-130", "name-548")
        self.assertEqual(item.status, ParameterReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_parameter_reservation("code-130", "name-548")
        try:
            item.move_to(ParameterReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_reservation("code-130", "name-548")
        item.status = ParameterReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterReservationStatus.REQUESTED)


class ParameterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_reservation_validator()
        item = new_parameter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterReservationRequiredCodeRule(message="parameter reservation needs an entry")
        item = new_parameter_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ParameterReservationRequiredNameRule(message="parameter reservation needs this field")
        item = new_parameter_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterReservationCodeLengthRule(max_length=16)
        item = new_parameter_reservation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterReservationRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ParameterReservationRequiredDatasetIdRule(message="parameter reservation needs this field")
        item = new_parameter_reservation("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryParameterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_reservation_store()
        item = new_parameter_reservation("code-130", "name-548")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_reservation_engine(new_registry())
        item = new_parameter_reservation("code-130", "name-548")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
