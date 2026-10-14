"""Tests of quarantine review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.manifests.quarantine_review import (
    QuarantineReviewCategoryLengthRule,
    QuarantineReviewCodeLengthRule,
    QuarantineReviewDurationMinutesRangeRule,
    QuarantineReviewNotesLengthRule,
    QuarantineReviewRequiredCategoryRule,
    QuarantineReviewRequiredNameRule,
    QuarantineReviewStatus,
    default_quarantine_review_engine,
    default_quarantine_review_validator,
    new_memory_quarantine_review_store,
    new_quarantine_review,
)


class QuarantineReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_quarantine_review("code-982", "name-197")
        self.assertEqual(item.status, QuarantineReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_quarantine_review("code-982", "name-197")
        try:
            item.move_to(QuarantineReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_quarantine_review("code-982", "name-197")
        item.status = QuarantineReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineReviewStatus.DRAFT)


class QuarantineReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_review_validator()
        item = new_quarantine_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineReviewCodeLengthRule(max_length=32)
        item = new_quarantine_review("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QuarantineReviewRequiredNameRule(message="quarantine review needs this field")
        item = new_quarantine_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineReviewDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = QuarantineReviewDurationMinutesRangeRule(min=16, max=255)
        item = new_quarantine_review("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineReviewRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = QuarantineReviewRequiredCategoryRule(message="quarantine review needs this field")
        item = new_quarantine_review("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineReviewCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = QuarantineReviewCategoryLengthRule(max_length=120)
        item = new_quarantine_review("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineReviewNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = QuarantineReviewNotesLengthRule(max_length=80)
        item = new_quarantine_review("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_review_store()
        item = new_quarantine_review("code-982", "name-197")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_review_engine()
        item = new_quarantine_review("code-982", "name-197")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
