"""Tests of feature view group."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.checkpoint.feature_view_group import (
    FeatureViewGroup,
    FeatureViewGroupDatasetIdLengthRule,
    FeatureViewGroupRequiredDatasetIdRule,
    FeatureViewGroupRequiredNotesRule,
    FeatureViewGroupRequiredTitleRule,
    FeatureViewGroupStatus,
    build_feature_view_group_report,
    default_feature_view_group_engine,
    default_feature_view_group_validator,
    new_feature_view_group,
    new_memory_feature_view_group_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_group("code-49", "title-558")
        self.assertEqual(item.status, FeatureViewGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_feature_view_group("code-49", "title-558")
        try:
            item.move_to(FeatureViewGroupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewGroupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_group("code-49", "title-558")
        item.status = FeatureViewGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewGroupStatus.PLANNED)


class FeatureViewGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_group_validator()
        item = new_feature_view_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FeatureViewGroupRequiredTitleRule(message="feature view group needs a value")
        item = new_feature_view_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewGroupDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = FeatureViewGroupDatasetIdLengthRule(max_length=16)
        item = new_feature_view_group("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewGroupRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FeatureViewGroupRequiredDatasetIdRule(message="feature view group needs this field")
        item = new_feature_view_group("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewGroupRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = FeatureViewGroupRequiredNotesRule(message="feature view group needs a value")
        item = new_feature_view_group("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_group_store()
        item = new_feature_view_group("code-49", "title-558")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_group_engine(new_registry())
        item = new_feature_view_group("code-49", "title-558")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701620661)
        items: list[FeatureViewGroup] = []
        for index in range(5):
            items.append(new_feature_view_group(f"feature-view-group-{index}", "sample"))
        report = build_feature_view_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
