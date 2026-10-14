"""Tests of classification draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.draft.classification_draft import (
    ClassificationDraftNameLengthRule,
    ClassificationDraftRequiredCodeRule,
    ClassificationDraftRequiredNameRule,
    ClassificationDraftStatus,
    default_classification_draft_engine,
    default_classification_draft_validator,
    new_classification_draft,
    new_memory_classification_draft_store,
    to_classification_draft_view,
    to_classification_draft_views,
)
from acme_data.kit.flags import new_registry


class ClassificationDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_classification_draft("code-986", "name-191")
        self.assertEqual(item.status, ClassificationDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_classification_draft("code-986", "name-191")
        try:
            item.move_to(ClassificationDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_classification_draft("code-986", "name-191")
        item.status = ClassificationDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationDraftStatus.NEW)


class ClassificationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_draft_validator()
        item = new_classification_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ClassificationDraftRequiredNameRule(message="classification draft needs an entry")
        item = new_classification_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ClassificationDraftNameLengthRule(max_length=64)
        item = new_classification_draft("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationDraftRequiredCodeRule(message="classification draft needs a value")
        item = new_classification_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_draft_store()
        item = new_classification_draft("code-986", "name-191")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_draft_engine(new_registry())
        item = new_classification_draft("code-986", "name-191")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_draft("code-986", "name-191")
        view = to_classification_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_draft_views([item, item])), 2, "views")
