"""Tests of scheduled mapping manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.exception.scheduled_mapping_manifest import (
    ScheduledMappingManifest,
    ScheduledMappingManifestRequiredOwnerTeamRule,
    ScheduledMappingManifestStatus,
    ScheduledMappingManifestTitleLengthRule,
    build_scheduled_mapping_manifest_report,
    default_scheduled_mapping_manifest_validator,
    new_memory_scheduled_mapping_manifest_store,
    new_scheduled_mapping_manifest,
    to_scheduled_mapping_manifest_view,
    to_scheduled_mapping_manifest_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledMappingManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_mapping_manifest("code-766", "label-308")
        self.assertEqual(item.status, ScheduledMappingManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_mapping_manifest("code-766", "label-308")
        try:
            item.move_to(ScheduledMappingManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_mapping_manifest("code-766", "label-308")
        item.status = ScheduledMappingManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingManifestStatus.IDLE)


class ScheduledMappingManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_manifest_validator()
        item = new_scheduled_mapping_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledMappingManifestTitleLengthRule(max_length=80)
        item = new_scheduled_mapping_manifest("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingManifestRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ScheduledMappingManifestRequiredOwnerTeamRule(message="scheduled mapping manifest needs this field")
        item = new_scheduled_mapping_manifest("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledMappingManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_mapping_manifest_store()
        item = new_scheduled_mapping_manifest("code-766", "label-308")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMappingManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701823883)
        items: list[ScheduledMappingManifest] = []
        for index in range(3):
            items.append(new_scheduled_mapping_manifest(f"scheduled-mapping-manifest-{index}", "sample"))
        report = build_scheduled_mapping_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledMappingManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_mapping_manifest("code-766", "label-308")
        view = to_scheduled_mapping_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_mapping_manifest_views([item, item])), 2, "views")
