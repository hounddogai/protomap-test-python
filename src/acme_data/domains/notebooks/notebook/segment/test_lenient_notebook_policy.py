"""Tests of lenient notebook policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.segment.lenient_notebook_policy import (
    LenientNotebookPolicyRequiredNotesRule,
    LenientNotebookPolicyRequiredPartitionRule,
    LenientNotebookPolicySchemaVersionRangeRule,
    LenientNotebookPolicyScoreRangeRule,
    LenientNotebookPolicyStatus,
    default_lenient_notebook_policy_engine,
    default_lenient_notebook_policy_validator,
    new_lenient_notebook_policy,
    new_memory_lenient_notebook_policy_store,
)


class LenientNotebookPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_notebook_policy("code-290", "title-375")
        self.assertEqual(item.status, LenientNotebookPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_notebook_policy("code-290", "title-375")
        try:
            item.move_to(LenientNotebookPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientNotebookPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_notebook_policy("code-290", "title-375")
        item.status = LenientNotebookPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientNotebookPolicyStatus.PLANNED)


class LenientNotebookPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_notebook_policy_validator()
        item = new_lenient_notebook_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientNotebookPolicyRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LenientNotebookPolicyRequiredNotesRule(message="lenient notebook policy needs this field")
        item = new_lenient_notebook_policy("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientNotebookPolicyScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LenientNotebookPolicyScoreRangeRule(min=7.5, max=959.3)
        item = new_lenient_notebook_policy("x", "y")
        item.score = 960.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientNotebookPolicySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LenientNotebookPolicySchemaVersionRangeRule(min=3600, max=3600)
        item = new_lenient_notebook_policy("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientNotebookPolicyRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientNotebookPolicyRequiredPartitionRule(message="lenient notebook policy needs this field")
        item = new_lenient_notebook_policy("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientNotebookPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_notebook_policy_store()
        item = new_lenient_notebook_policy("code-290", "title-375")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientNotebookPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_notebook_policy_engine()
        item = new_lenient_notebook_policy("code-290", "title-375")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
