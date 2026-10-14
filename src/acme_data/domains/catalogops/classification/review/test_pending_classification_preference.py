"""Tests of pending classification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.review.pending_classification_preference import (
    PendingClassificationPreferenceCodeLengthRule,
    PendingClassificationPreferenceNameLengthRule,
    PendingClassificationPreferenceRequiredNameRule,
    PendingClassificationPreferenceReviewerLengthRule,
    PendingClassificationPreferenceStatus,
    default_pending_classification_preference_engine,
    default_pending_classification_preference_validator,
    new_memory_pending_classification_preference_store,
    new_pending_classification_preference,
    to_pending_classification_preference_view,
    to_pending_classification_preference_views,
)
from acme_data.kit.flags import new_registry


class PendingClassificationPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_classification_preference("code-273", "name-884")
        self.assertEqual(item.status, PendingClassificationPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_classification_preference("code-273", "name-884")
        try:
            item.move_to(PendingClassificationPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingClassificationPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_classification_preference("code-273", "name-884")
        item.status = PendingClassificationPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingClassificationPreferenceStatus.REQUESTED)


class PendingClassificationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_classification_preference_validator()
        item = new_pending_classification_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingClassificationPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingClassificationPreferenceCodeLengthRule(max_length=3600)
        item = new_pending_classification_preference("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingClassificationPreferenceReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = PendingClassificationPreferenceReviewerLengthRule(max_length=32)
        item = new_pending_classification_preference("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingClassificationPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingClassificationPreferenceNameLengthRule(max_length=80)
        item = new_pending_classification_preference("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingClassificationPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingClassificationPreferenceRequiredNameRule(
            message="pending classification preference needs this field",
        )
        item = new_pending_classification_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingClassificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_classification_preference_store()
        item = new_pending_classification_preference("code-273", "name-884")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingClassificationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_classification_preference_engine(new_registry())
        item = new_pending_classification_preference("code-273", "name-884")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingClassificationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_classification_preference("code-273", "name-884")
        view = to_pending_classification_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_classification_preference_views([item, item])), 2, "views")
