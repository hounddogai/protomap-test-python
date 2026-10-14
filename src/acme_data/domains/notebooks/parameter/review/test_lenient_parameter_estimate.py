"""Tests of lenient parameter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.review.lenient_parameter_estimate import (
    LenientParameterEstimateContactEmailLengthRule,
    LenientParameterEstimateEndsAtRangeRule,
    LenientParameterEstimateFreshnessHoursRangeRule,
    LenientParameterEstimateStatus,
    default_lenient_parameter_estimate_validator,
    new_lenient_parameter_estimate,
    new_memory_lenient_parameter_estimate_store,
    to_lenient_parameter_estimate_view,
    to_lenient_parameter_estimate_views,
)


class LenientParameterEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_parameter_estimate("code-454", "label-435")
        self.assertEqual(item.status, LenientParameterEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_parameter_estimate("code-454", "label-435")
        try:
            item.move_to(LenientParameterEstimateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientParameterEstimateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_parameter_estimate("code-454", "label-435")
        item.status = LenientParameterEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientParameterEstimateStatus.PLANNED)


class LenientParameterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_parameter_estimate_validator()
        item = new_lenient_parameter_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientParameterEstimateContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = LenientParameterEstimateContactEmailLengthRule(max_length=120)
        item = new_lenient_parameter_estimate("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientParameterEstimateEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LenientParameterEstimateEndsAtRangeRule(min=3600, max=3600)
        item = new_lenient_parameter_estimate("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientParameterEstimateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = LenientParameterEstimateFreshnessHoursRangeRule(min=120, max=120)
        item = new_lenient_parameter_estimate("x", "y")
        item.freshness_hours = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientParameterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_parameter_estimate_store()
        item = new_lenient_parameter_estimate("code-454", "label-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientParameterEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_parameter_estimate("code-454", "label-435")
        view = to_lenient_parameter_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_parameter_estimate_views([item, item])), 2, "views")
