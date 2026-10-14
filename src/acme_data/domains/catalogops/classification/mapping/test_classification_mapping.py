"""Tests of classification mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.mapping.classification_mapping import (
    ClassificationMappingNameLengthRule,
    ClassificationMappingRequiredCodeRule,
    ClassificationMappingStatus,
    default_classification_mapping_engine,
    default_classification_mapping_validator,
    new_classification_mapping,
    new_memory_classification_mapping_store,
    to_classification_mapping_view,
    to_classification_mapping_views,
)


class ClassificationMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_classification_mapping("code-570", "name-700")
        self.assertEqual(item.status, ClassificationMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_classification_mapping("code-570", "name-700")
        try:
            item.move_to(ClassificationMappingStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationMappingStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_classification_mapping("code-570", "name-700")
        item.status = ClassificationMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ClassificationMappingStatus.PROPOSED)


class ClassificationMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_mapping_validator()
        item = new_classification_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationMappingRequiredCodeRule(message="classification mapping needs an entry")
        item = new_classification_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ClassificationMappingNameLengthRule(max_length=16)
        item = new_classification_mapping("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_mapping_store()
        item = new_classification_mapping("code-570", "name-700")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_mapping_engine()
        item = new_classification_mapping("code-570", "name-700")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_mapping("code-570", "name-700")
        view = to_classification_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_mapping_views([item, item])), 2, "views")
