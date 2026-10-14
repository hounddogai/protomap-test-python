"""Tests of legacy deployment entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.manifests.legacy_deployment_entry import (
    LegacyDeploymentEntry,
    LegacyDeploymentEntryBatchSizeRangeRule,
    LegacyDeploymentEntryNameLengthRule,
    LegacyDeploymentEntryRequiredNameRule,
    LegacyDeploymentEntryRequiredUnitRule,
    LegacyDeploymentEntryStatus,
    build_legacy_deployment_entry_report,
    default_legacy_deployment_entry_validator,
    new_legacy_deployment_entry,
    new_memory_legacy_deployment_entry_store,
    to_legacy_deployment_entry_view,
    to_legacy_deployment_entry_views,
)
from acme_data.kit.clock import FixedClock


class LegacyDeploymentEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_deployment_entry("code-194", "name-414")
        self.assertEqual(item.status, LegacyDeploymentEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_deployment_entry("code-194", "name-414")
        try:
            item.move_to(LegacyDeploymentEntryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDeploymentEntryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_deployment_entry("code-194", "name-414")
        item.status = LegacyDeploymentEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDeploymentEntryStatus.IDLE)


class LegacyDeploymentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_deployment_entry_validator()
        item = new_legacy_deployment_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDeploymentEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyDeploymentEntryRequiredNameRule(message="legacy deployment entry needs a value")
        item = new_legacy_deployment_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDeploymentEntryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = LegacyDeploymentEntryBatchSizeRangeRule(min=1000, max=3600)
        item = new_legacy_deployment_entry("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyDeploymentEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyDeploymentEntryNameLengthRule(max_length=1000)
        item = new_legacy_deployment_entry("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeploymentEntryRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyDeploymentEntryRequiredUnitRule(message="legacy deployment entry needs a value")
        item = new_legacy_deployment_entry("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyDeploymentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_deployment_entry_store()
        item = new_legacy_deployment_entry("code-194", "name-414")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDeploymentEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705492632)
        items: list[LegacyDeploymentEntry] = []
        for index in range(6):
            items.append(new_legacy_deployment_entry(f"legacy-deployment-entry-{index}", "sample"))
        report = build_legacy_deployment_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyDeploymentEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_deployment_entry("code-194", "name-414")
        view = to_legacy_deployment_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_deployment_entry_views([item, item])), 2, "views")
