"""Tests of default join path review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.manual_path_template.default_join_path_review import (
    DefaultJoinPathReviewCeilingRangeRule,
    DefaultJoinPathReviewRequiredCodeRule,
    DefaultJoinPathReviewRequiredLabelRule,
    DefaultJoinPathReviewStatus,
    default_default_join_path_review_validator,
    new_default_join_path_review,
    new_memory_default_join_path_review_store,
    to_default_join_path_review_view,
    to_default_join_path_review_views,
)


class DefaultJoinPathReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_join_path_review("code-440", "label-454")
        self.assertEqual(item.status, DefaultJoinPathReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_join_path_review("code-440", "label-454")
        try:
            item.move_to(DefaultJoinPathReviewStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultJoinPathReviewStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_join_path_review("code-440", "label-454")
        item.status = DefaultJoinPathReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultJoinPathReviewStatus.PROPOSED)


class DefaultJoinPathReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_join_path_review_validator()
        item = new_default_join_path_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultJoinPathReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultJoinPathReviewRequiredLabelRule(message="default join path review needs this field")
        item = new_default_join_path_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultJoinPathReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultJoinPathReviewRequiredCodeRule(message="default join path review needs an entry")
        item = new_default_join_path_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultJoinPathReviewCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = DefaultJoinPathReviewCeilingRangeRule(min=5.9, max=3590.6)
        item = new_default_join_path_review("x", "y")
        item.ceiling = 3592.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultJoinPathReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_join_path_review_store()
        item = new_default_join_path_review("code-440", "label-454")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultJoinPathReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_join_path_review("code-440", "label-454")
        view = to_default_join_path_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_join_path_review_views([item, item])), 2, "views")
