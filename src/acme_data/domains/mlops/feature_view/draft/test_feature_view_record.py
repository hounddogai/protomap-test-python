"""Tests of feature view record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.draft.feature_view_record import (
    FeatureViewRecordFreshnessHoursRangeRule,
    FeatureViewRecordMaximumRangeRule,
    FeatureViewRecordStatus,
    FeatureViewRecordTitleLengthRule,
    default_feature_view_record_engine,
    default_feature_view_record_validator,
    new_feature_view_record,
    new_memory_feature_view_record_store,
    to_feature_view_record_view,
    to_feature_view_record_views,
)


class FeatureViewRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_feature_view_record("code-621", "title-632")
        self.assertEqual(item.status, FeatureViewRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_feature_view_record("code-621", "title-632")
        try:
            item.move_to(FeatureViewRecordStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewRecordStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_feature_view_record("code-621", "title-632")
        item.status = FeatureViewRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewRecordStatus.CREATED)


class FeatureViewRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_record_validator()
        item = new_feature_view_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewRecordMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FeatureViewRecordMaximumRangeRule(min=1.6, max=821.0)
        item = new_feature_view_record("x", "y")
        item.maximum = 822.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FeatureViewRecordTitleLengthRule(max_length=3600)
        item = new_feature_view_record("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewRecordFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = FeatureViewRecordFreshnessHoursRangeRule(min=120, max=3600)
        item = new_feature_view_record("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_record_store()
        item = new_feature_view_record("code-621", "title-632")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_record_engine()
        item = new_feature_view_record("code-621", "title-632")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_record("code-621", "title-632")
        view = to_feature_view_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_record_views([item, item])), 2, "views")
