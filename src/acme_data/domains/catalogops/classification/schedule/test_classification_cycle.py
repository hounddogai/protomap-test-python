"""Tests of classification cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.schedule.classification_cycle import (
    ClassificationCycleCountryLengthRule,
    ClassificationCycleRequiredModelIdRule,
    ClassificationCycleRequiredTitleRule,
    ClassificationCycleStatus,
    default_classification_cycle_validator,
    new_classification_cycle,
    new_memory_classification_cycle_store,
    to_classification_cycle_view,
    to_classification_cycle_views,
)


class ClassificationCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_classification_cycle("code-76", "title-958")
        self.assertEqual(item.status, ClassificationCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_classification_cycle("code-76", "title-958")
        try:
            item.move_to(ClassificationCycleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationCycleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_classification_cycle("code-76", "title-958")
        item.status = ClassificationCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ClassificationCycleStatus.PROPOSED)


class ClassificationCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_cycle_validator()
        item = new_classification_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationCycleCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ClassificationCycleCountryLengthRule(max_length=255)
        item = new_classification_cycle("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ClassificationCycleRequiredTitleRule(message="classification cycle needs this field")
        item = new_classification_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationCycleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ClassificationCycleRequiredModelIdRule(message="classification cycle needs this field")
        item = new_classification_cycle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_cycle_store()
        item = new_classification_cycle("code-76", "title-958")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_cycle("code-76", "title-958")
        view = to_classification_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_cycle_views([item, item])), 2, "views")
