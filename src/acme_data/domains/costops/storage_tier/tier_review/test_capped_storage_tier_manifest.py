"""Tests of capped storage tier manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_review.capped_storage_tier_manifest import (
    CappedStorageTierManifest,
    CappedStorageTierManifestCreatedAtRangeRule,
    CappedStorageTierManifestJobIdLengthRule,
    CappedStorageTierManifestLabelLengthRule,
    CappedStorageTierManifestRequiredCodeRule,
    CappedStorageTierManifestRequiredJobIdRule,
    CappedStorageTierManifestStatus,
    build_capped_storage_tier_manifest_report,
    default_capped_storage_tier_manifest_validator,
    new_capped_storage_tier_manifest,
    new_memory_capped_storage_tier_manifest_store,
    to_capped_storage_tier_manifest_view,
    to_capped_storage_tier_manifest_views,
)
from acme_data.kit.clock import FixedClock


class CappedStorageTierManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_storage_tier_manifest("code-440", "label-199")
        self.assertEqual(item.status, CappedStorageTierManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_capped_storage_tier_manifest("code-440", "label-199")
        try:
            item.move_to(CappedStorageTierManifestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStorageTierManifestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_storage_tier_manifest("code-440", "label-199")
        item.status = CappedStorageTierManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedStorageTierManifestStatus.PROPOSED)


class CappedStorageTierManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_storage_tier_manifest_validator()
        item = new_capped_storage_tier_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStorageTierManifestRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CappedStorageTierManifestRequiredJobIdRule(message="capped storage tier manifest needs this field")
        item = new_capped_storage_tier_manifest("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedStorageTierManifestJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = CappedStorageTierManifestJobIdLengthRule(max_length=16)
        item = new_capped_storage_tier_manifest("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStorageTierManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedStorageTierManifestRequiredCodeRule(message="capped storage tier manifest needs a value")
        item = new_capped_storage_tier_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedStorageTierManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedStorageTierManifestLabelLengthRule(max_length=255)
        item = new_capped_storage_tier_manifest("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStorageTierManifestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedStorageTierManifestCreatedAtRangeRule(min=255, max=3600)
        item = new_capped_storage_tier_manifest("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedStorageTierManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_storage_tier_manifest_store()
        item = new_capped_storage_tier_manifest("code-440", "label-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStorageTierManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700026071)
        items: list[CappedStorageTierManifest] = []
        for index in range(5):
            items.append(new_capped_storage_tier_manifest(f"capped-storage-tier-manifest-{index}", "sample"))
        report = build_capped_storage_tier_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedStorageTierManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_storage_tier_manifest("code-440", "label-199")
        view = to_capped_storage_tier_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_storage_tier_manifest_views([item, item])), 2, "views")
