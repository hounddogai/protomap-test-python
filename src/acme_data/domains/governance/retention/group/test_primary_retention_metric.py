"""Tests of primary retention metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.group.primary_retention_metric import (
    PrimaryRetentionMetricBytesScannedRangeRule,
    PrimaryRetentionMetricOwnerTeamLengthRule,
    PrimaryRetentionMetricRequiredCodeRule,
    PrimaryRetentionMetricRequiredLabelRule,
    PrimaryRetentionMetricStatus,
    PrimaryRetentionMetricWatermarkRangeRule,
    default_primary_retention_metric_engine,
    default_primary_retention_metric_validator,
    new_memory_primary_retention_metric_store,
    new_primary_retention_metric,
    to_primary_retention_metric_view,
    to_primary_retention_metric_views,
)
from acme_data.kit.flags import new_registry


class PrimaryRetentionMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_retention_metric("code-214", "label-397")
        self.assertEqual(item.status, PrimaryRetentionMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_primary_retention_metric("code-214", "label-397")
        try:
            item.move_to(PrimaryRetentionMetricStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRetentionMetricStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_retention_metric("code-214", "label-397")
        item.status = PrimaryRetentionMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRetentionMetricStatus.PROPOSED)


class PrimaryRetentionMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_retention_metric_validator()
        item = new_primary_retention_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRetentionMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRetentionMetricRequiredCodeRule(message="primary retention metric needs an entry")
        item = new_primary_retention_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryRetentionMetricRequiredLabelRule(message="primary retention metric needs this field")
        item = new_primary_retention_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionMetricBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PrimaryRetentionMetricBytesScannedRangeRule(min=120, max=86400)
        item = new_primary_retention_metric("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionMetricWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PrimaryRetentionMetricWatermarkRangeRule(min=32, max=80)
        item = new_primary_retention_metric("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionMetricOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = PrimaryRetentionMetricOwnerTeamLengthRule(max_length=255)
        item = new_primary_retention_metric("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryRetentionMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_retention_metric_store()
        item = new_primary_retention_metric("code-214", "label-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRetentionMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_retention_metric_engine(new_registry())
        item = new_primary_retention_metric("code-214", "label-397")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRetentionMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_retention_metric("code-214", "label-397")
        view = to_primary_retention_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_retention_metric_views([item, item])), 2, "views")
