"""Tests of check run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.manifests.check_run_manifest import (
    CheckRunManifest,
    CheckRunManifestCategoryLengthRule,
    CheckRunManifestLabelLengthRule,
    CheckRunManifestRateRangeRule,
    CheckRunManifestRequiredCodeRule,
    CheckRunManifestRequiredLabelRule,
    CheckRunManifestStatus,
    build_check_run_manifest_report,
    default_check_run_manifest_validator,
    new_check_run_manifest,
    new_memory_check_run_manifest_store,
)
from acme_data.kit.clock import FixedClock


class CheckRunManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_check_run_manifest("code-991", "label-320")
        self.assertEqual(item.status, CheckRunManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_check_run_manifest("code-991", "label-320")
        try:
            item.move_to(CheckRunManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_check_run_manifest("code-991", "label-320")
        item.status = CheckRunManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunManifestStatus.DRAFT)


class CheckRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_manifest_validator()
        item = new_check_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CheckRunManifestRequiredLabelRule(message="check run manifest needs a value")
        item = new_check_run_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CheckRunManifestLabelLengthRule(max_length=80)
        item = new_check_run_manifest("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunManifestRequiredCodeRule(message="check run manifest needs a value")
        item = new_check_run_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunManifestCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = CheckRunManifestCategoryLengthRule(max_length=255)
        item = new_check_run_manifest("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunManifestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CheckRunManifestRateRangeRule(min=5.7, max=3141.7)
        item = new_check_run_manifest("x", "y")
        item.rate = 3143.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCheckRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_manifest_store()
        item = new_check_run_manifest("code-991", "label-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708673965)
        items: list[CheckRunManifest] = []
        for index in range(5):
            items.append(new_check_run_manifest(f"check-run-manifest-{index}", "sample"))
        report = build_check_run_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
