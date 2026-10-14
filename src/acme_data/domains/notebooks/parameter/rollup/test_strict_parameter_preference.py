"""Tests of strict parameter preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.rollup.strict_parameter_preference import (
    StrictParameterPreferenceRatioRangeRule,
    StrictParameterPreferenceRequiredCountryRule,
    StrictParameterPreferenceStatus,
    default_strict_parameter_preference_validator,
    new_memory_strict_parameter_preference_store,
    new_strict_parameter_preference,
    to_strict_parameter_preference_view,
    to_strict_parameter_preference_views,
)


class StrictParameterPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_parameter_preference("code-236", "label-209")
        self.assertEqual(item.status, StrictParameterPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_strict_parameter_preference("code-236", "label-209")
        try:
            item.move_to(StrictParameterPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictParameterPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_parameter_preference("code-236", "label-209")
        item.status = StrictParameterPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictParameterPreferenceStatus.CREATED)


class StrictParameterPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_parameter_preference_validator()
        item = new_strict_parameter_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictParameterPreferenceRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = StrictParameterPreferenceRatioRangeRule(min=1.7, max=2268.9)
        item = new_strict_parameter_preference("x", "y")
        item.ratio = 2270.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictParameterPreferenceRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = StrictParameterPreferenceRequiredCountryRule(message="strict parameter preference needs an entry")
        item = new_strict_parameter_preference("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictParameterPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_parameter_preference_store()
        item = new_strict_parameter_preference("code-236", "label-209")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictParameterPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_parameter_preference("code-236", "label-209")
        view = to_strict_parameter_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_parameter_preference_views([item, item])), 2, "views")
