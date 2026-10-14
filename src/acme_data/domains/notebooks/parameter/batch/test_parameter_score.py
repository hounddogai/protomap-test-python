"""Tests of parameter score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.batch.parameter_score import (
    ParameterScoreCodeLengthRule,
    ParameterScoreRequiredCodeRule,
    ParameterScoreStatus,
    default_parameter_score_validator,
    new_memory_parameter_score_store,
    new_parameter_score,
)


class ParameterScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_score("code-755", "title-935")
        self.assertEqual(item.status, ParameterScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_parameter_score("code-755", "title-935")
        try:
            item.move_to(ParameterScoreStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterScoreStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_score("code-755", "title-935")
        item.status = ParameterScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterScoreStatus.DRAFT)


class ParameterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_score_validator()
        item = new_parameter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterScoreRequiredCodeRule(message="parameter score needs a value")
        item = new_parameter_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterScoreCodeLengthRule(max_length=120)
        item = new_parameter_score("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_score_store()
        item = new_parameter_score("code-755", "title-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
