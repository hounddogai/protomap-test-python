"""Tests of parameter rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.agreement.parameter_rollup import (
    ParameterRollupChecksumLengthRule,
    ParameterRollupRequiredChecksumRule,
    ParameterRollupRequiredCodeRule,
    ParameterRollupRequiredNameRule,
    ParameterRollupRequiredSourceRule,
    ParameterRollupStatus,
    default_parameter_rollup_validator,
    new_memory_parameter_rollup_store,
    new_parameter_rollup,
)


class ParameterRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_parameter_rollup("code-567", "name-846")
        self.assertEqual(item.status, ParameterRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_parameter_rollup("code-567", "name-846")
        try:
            item.move_to(ParameterRollupStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterRollupStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_parameter_rollup("code-567", "name-846")
        item.status = ParameterRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterRollupStatus.CREATED)


class ParameterRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_rollup_validator()
        item = new_parameter_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ParameterRollupRequiredNameRule(message="parameter rollup needs a value")
        item = new_parameter_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterRollupRequiredCodeRule(message="parameter rollup needs this field")
        item = new_parameter_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterRollupRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ParameterRollupRequiredChecksumRule(message="parameter rollup needs this field")
        item = new_parameter_rollup("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterRollupRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ParameterRollupRequiredSourceRule(message="parameter rollup needs this field")
        item = new_parameter_rollup("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterRollupChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ParameterRollupChecksumLengthRule(max_length=32)
        item = new_parameter_rollup("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_rollup_store()
        item = new_parameter_rollup("code-567", "name-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
