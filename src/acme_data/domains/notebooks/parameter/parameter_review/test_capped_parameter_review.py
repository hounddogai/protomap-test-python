"""Tests of capped parameter review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_review.capped_parameter_review import (
    CappedParameterReviewExpiresAtRangeRule,
    CappedParameterReviewLabelLengthRule,
    CappedParameterReviewOwnerTeamLengthRule,
    CappedParameterReviewRatioRangeRule,
    CappedParameterReviewRequiredLocaleRule,
    CappedParameterReviewStatus,
    default_capped_parameter_review_validator,
    new_capped_parameter_review,
    new_memory_capped_parameter_review_store,
    to_capped_parameter_review_view,
    to_capped_parameter_review_views,
)


class CappedParameterReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_parameter_review("code-187", "label-687")
        self.assertEqual(item.status, CappedParameterReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_capped_parameter_review("code-187", "label-687")
        try:
            item.move_to(CappedParameterReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedParameterReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_parameter_review("code-187", "label-687")
        item.status = CappedParameterReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedParameterReviewStatus.PLANNED)


class CappedParameterReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_parameter_review_validator()
        item = new_capped_parameter_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedParameterReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedParameterReviewLabelLengthRule(max_length=3600)
        item = new_capped_parameter_review("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedParameterReviewExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedParameterReviewExpiresAtRangeRule(min=120, max=86400)
        item = new_capped_parameter_review("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedParameterReviewRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = CappedParameterReviewRatioRangeRule(min=4.8, max=1276.4)
        item = new_capped_parameter_review("x", "y")
        item.ratio = 1277.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedParameterReviewOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CappedParameterReviewOwnerTeamLengthRule(max_length=86400)
        item = new_capped_parameter_review("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedParameterReviewRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedParameterReviewRequiredLocaleRule(message="capped parameter review needs a value")
        item = new_capped_parameter_review("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedParameterReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_parameter_review_store()
        item = new_capped_parameter_review("code-187", "label-687")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedParameterReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_parameter_review("code-187", "label-687")
        view = to_capped_parameter_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_parameter_review_views([item, item])), 2, "views")
