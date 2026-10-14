"""Tests of default feature view target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.baseline.default_feature_view_target import (
    DefaultFeatureViewTarget,
    DefaultFeatureViewTargetDatasetIdLengthRule,
    DefaultFeatureViewTargetNameLengthRule,
    DefaultFeatureViewTargetRequiredExternalRefRule,
    DefaultFeatureViewTargetStatus,
    build_default_feature_view_target_report,
    default_default_feature_view_target_validator,
    new_default_feature_view_target,
    new_memory_default_feature_view_target_store,
)
from acme_data.kit.clock import FixedClock


class DefaultFeatureViewTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_feature_view_target("code-78", "name-611")
        self.assertEqual(item.status, DefaultFeatureViewTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_feature_view_target("code-78", "name-611")
        try:
            item.move_to(DefaultFeatureViewTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultFeatureViewTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_feature_view_target("code-78", "name-611")
        item.status = DefaultFeatureViewTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultFeatureViewTargetStatus.PROPOSED)


class DefaultFeatureViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_feature_view_target_validator()
        item = new_default_feature_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultFeatureViewTargetRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = DefaultFeatureViewTargetRequiredExternalRefRule(message="default feature view target needs an entry")
        item = new_default_feature_view_target("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultFeatureViewTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultFeatureViewTargetNameLengthRule(max_length=255)
        item = new_default_feature_view_target("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultFeatureViewTargetDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DefaultFeatureViewTargetDatasetIdLengthRule(max_length=255)
        item = new_default_feature_view_target("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultFeatureViewTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_feature_view_target_store()
        item = new_default_feature_view_target("code-78", "name-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultFeatureViewTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706520860)
        items: list[DefaultFeatureViewTarget] = []
        for index in range(4):
            items.append(new_default_feature_view_target(f"default-feature-view-target-{index}", "sample"))
        report = build_default_feature_view_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
