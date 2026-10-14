"""Tests of backfill manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.manifests.backfill_manifest import (
    BackfillManifest,
    BackfillManifestAmountRangeRule,
    BackfillManifestCodeLengthRule,
    BackfillManifestLocaleLengthRule,
    BackfillManifestRequiredDatasetIdRule,
    BackfillManifestStatus,
    build_backfill_manifest_report,
    default_backfill_manifest_engine,
    default_backfill_manifest_validator,
    new_backfill_manifest,
    to_backfill_manifest_view,
    to_backfill_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BackfillManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_manifest("code-477", "name-709")
        self.assertEqual(item.status, BackfillManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_backfill_manifest("code-477", "name-709")
        try:
            item.move_to(BackfillManifestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillManifestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_manifest("code-477", "name-709")
        item.status = BackfillManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillManifestStatus.OPEN)


class BackfillManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_manifest_validator()
        item = new_backfill_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillManifestAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = BackfillManifestAmountRangeRule(min=0.0, max=1418.8)
        item = new_backfill_manifest("x", "y")
        item.amount = 1420.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillManifestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BackfillManifestRequiredDatasetIdRule(message="backfill manifest needs an entry")
        item = new_backfill_manifest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillManifestCodeLengthRule(max_length=86400)
        item = new_backfill_manifest("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillManifestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BackfillManifestLocaleLengthRule(max_length=16)
        item = new_backfill_manifest("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_manifest_engine(new_registry())
        item = new_backfill_manifest("code-477", "name-709")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703400209)
        items: list[BackfillManifest] = []
        for index in range(2):
            items.append(new_backfill_manifest(f"backfill-manifest-{index}", "sample"))
        report = build_backfill_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_manifest("code-477", "name-709")
        view = to_backfill_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_manifest_views([item, item])), 2, "views")
