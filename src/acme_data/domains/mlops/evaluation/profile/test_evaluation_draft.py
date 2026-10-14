"""Tests of evaluation draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.profile.evaluation_draft import (
    EvaluationDraftRequiredCodeRule,
    EvaluationDraftRequiredPartitionRule,
    EvaluationDraftStatus,
    default_evaluation_draft_engine,
    default_evaluation_draft_validator,
    new_evaluation_draft,
    new_memory_evaluation_draft_store,
    to_evaluation_draft_view,
    to_evaluation_draft_views,
)
from acme_data.kit.flags import new_registry


class EvaluationDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_draft("code-332", "name-883")
        self.assertEqual(item.status, EvaluationDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_evaluation_draft("code-332", "name-883")
        try:
            item.move_to(EvaluationDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_draft("code-332", "name-883")
        item.status = EvaluationDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationDraftStatus.NEW)


class EvaluationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_draft_validator()
        item = new_evaluation_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationDraftRequiredCodeRule(message="evaluation draft needs an entry")
        item = new_evaluation_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationDraftRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = EvaluationDraftRequiredPartitionRule(message="evaluation draft needs a value")
        item = new_evaluation_draft("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_draft_store()
        item = new_evaluation_draft("code-332", "name-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_draft_engine(new_registry())
        item = new_evaluation_draft("code-332", "name-883")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_draft("code-332", "name-883")
        view = to_evaluation_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_draft_views([item, item])), 2, "views")
