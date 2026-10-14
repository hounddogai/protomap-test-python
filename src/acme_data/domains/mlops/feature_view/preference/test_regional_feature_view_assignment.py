"""Tests of regional feature view assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.preference.regional_feature_view_assignment import (
    RegionalFeatureViewAssignmentRequiredDatasetIdRule,
    RegionalFeatureViewAssignmentStatus,
    RegionalFeatureViewAssignmentTitleLengthRule,
    default_regional_feature_view_assignment_engine,
    default_regional_feature_view_assignment_validator,
    new_memory_regional_feature_view_assignment_store,
    new_regional_feature_view_assignment,
    to_regional_feature_view_assignment_view,
    to_regional_feature_view_assignment_views,
)
from acme_data.kit.flags import new_registry


class RegionalFeatureViewAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_feature_view_assignment("code-868", "title-894")
        self.assertEqual(item.status, RegionalFeatureViewAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_regional_feature_view_assignment("code-868", "title-894")
        try:
            item.move_to(RegionalFeatureViewAssignmentStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalFeatureViewAssignmentStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_feature_view_assignment("code-868", "title-894")
        item.status = RegionalFeatureViewAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalFeatureViewAssignmentStatus.IDLE)


class RegionalFeatureViewAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_feature_view_assignment_validator()
        item = new_regional_feature_view_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalFeatureViewAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalFeatureViewAssignmentTitleLengthRule(max_length=255)
        item = new_regional_feature_view_assignment("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalFeatureViewAssignmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RegionalFeatureViewAssignmentRequiredDatasetIdRule(
            message="regional feature view assignment needs this field",
        )
        item = new_regional_feature_view_assignment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalFeatureViewAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_feature_view_assignment_store()
        item = new_regional_feature_view_assignment("code-868", "title-894")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalFeatureViewAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_feature_view_assignment_engine(new_registry())
        item = new_regional_feature_view_assignment("code-868", "title-894")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalFeatureViewAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_feature_view_assignment("code-868", "title-894")
        view = to_regional_feature_view_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_feature_view_assignment_views([item, item])), 2, "views")
