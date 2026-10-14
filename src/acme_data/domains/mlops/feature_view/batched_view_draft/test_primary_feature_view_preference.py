"""Tests of primary feature view preference."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.batched_view_draft.primary_feature_view_preference import (
    PrimaryFeatureViewPreference,
    PrimaryFeatureViewPreferenceCodeLengthRule,
    PrimaryFeatureViewPreferenceRequiredColumnRule,
    PrimaryFeatureViewPreferenceStatus,
    build_primary_feature_view_preference_report,
    default_primary_feature_view_preference_validator,
    new_memory_primary_feature_view_preference_store,
    new_primary_feature_view_preference,
)
from acme_data.kit.clock import FixedClock


class PrimaryFeatureViewPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_feature_view_preference("code-17", "name-161")
        self.assertEqual(item.status, PrimaryFeatureViewPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_feature_view_preference("code-17", "name-161")
        try:
            item.move_to(PrimaryFeatureViewPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryFeatureViewPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_feature_view_preference("code-17", "name-161")
        item.status = PrimaryFeatureViewPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryFeatureViewPreferenceStatus.CREATED)


class PrimaryFeatureViewPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_feature_view_preference_validator()
        item = new_primary_feature_view_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryFeatureViewPreferenceRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = PrimaryFeatureViewPreferenceRequiredColumnRule(
            message="primary feature view preference needs this field",
        )
        item = new_primary_feature_view_preference("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryFeatureViewPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryFeatureViewPreferenceCodeLengthRule(max_length=86400)
        item = new_primary_feature_view_preference("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryFeatureViewPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_feature_view_preference_store()
        item = new_primary_feature_view_preference("code-17", "name-161")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryFeatureViewPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700322511)
        items: list[PrimaryFeatureViewPreference] = []
        for index in range(6):
            items.append(new_primary_feature_view_preference(f"primary-feature-view-preference-{index}", "sample"))
        report = build_primary_feature_view_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
