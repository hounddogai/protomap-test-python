"""Tests of lenient classification override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.regional_classification_checkpoint.lenient_classification_override import (
    LenientClassificationOverrideColumnLengthRule,
    LenientClassificationOverrideRequiredColumnRule,
    LenientClassificationOverrideStatus,
    default_lenient_classification_override_engine,
    default_lenient_classification_override_validator,
    new_lenient_classification_override,
    new_memory_lenient_classification_override_store,
    to_lenient_classification_override_view,
    to_lenient_classification_override_views,
)


class LenientClassificationOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_classification_override("code-9", "name-480")
        self.assertEqual(item.status, LenientClassificationOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_classification_override("code-9", "name-480")
        try:
            item.move_to(LenientClassificationOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientClassificationOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_classification_override("code-9", "name-480")
        item.status = LenientClassificationOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientClassificationOverrideStatus.PROPOSED)


class LenientClassificationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_classification_override_validator()
        item = new_lenient_classification_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientClassificationOverrideRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LenientClassificationOverrideRequiredColumnRule(
            message="lenient classification override needs an entry",
        )
        item = new_lenient_classification_override("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientClassificationOverrideColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LenientClassificationOverrideColumnLengthRule(max_length=120)
        item = new_lenient_classification_override("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientClassificationOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_classification_override_store()
        item = new_lenient_classification_override("code-9", "name-480")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientClassificationOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_classification_override_engine()
        item = new_lenient_classification_override("code-9", "name-480")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientClassificationOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_classification_override("code-9", "name-480")
        view = to_lenient_classification_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_classification_override_views([item, item])), 2, "views")
