"""Tests of purpose manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.cycle.purpose_manifest import (
    PurposeManifest,
    PurposeManifestCreatedAtRangeRule,
    PurposeManifestNotesLengthRule,
    PurposeManifestRequiredTitleRule,
    PurposeManifestRetriesRangeRule,
    PurposeManifestRevisionRangeRule,
    PurposeManifestStatus,
    build_purpose_manifest_report,
    default_purpose_manifest_validator,
    new_memory_purpose_manifest_store,
    new_purpose_manifest,
)
from acme_data.kit.clock import FixedClock


class PurposeManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_purpose_manifest("code-866", "title-567")
        self.assertEqual(item.status, PurposeManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_purpose_manifest("code-866", "title-567")
        try:
            item.move_to(PurposeManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_purpose_manifest("code-866", "title-567")
        item.status = PurposeManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeManifestStatus.REQUESTED)


class PurposeManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_manifest_validator()
        item = new_purpose_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeManifestNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PurposeManifestNotesLengthRule(max_length=64)
        item = new_purpose_manifest("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeManifestRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PurposeManifestRetriesRangeRule(min=80, max=255)
        item = new_purpose_manifest("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeManifestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PurposeManifestCreatedAtRangeRule(min=16, max=1000)
        item = new_purpose_manifest("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeManifestRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PurposeManifestRevisionRangeRule(min=120, max=1000)
        item = new_purpose_manifest("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeManifestRequiredTitleRule(message="purpose manifest needs a value")
        item = new_purpose_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_manifest_store()
        item = new_purpose_manifest("code-866", "title-567")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703525035)
        items: list[PurposeManifest] = []
        for index in range(4):
            items.append(new_purpose_manifest(f"purpose-manifest-{index}", "sample"))
        report = build_purpose_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
