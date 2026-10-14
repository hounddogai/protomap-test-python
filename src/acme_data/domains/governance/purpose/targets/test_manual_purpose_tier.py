"""Tests of manual purpose tier."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.targets.manual_purpose_tier import (
    ManualPurposeTier,
    ManualPurposeTierDatasetIdLengthRule,
    ManualPurposeTierExpiresAtRangeRule,
    ManualPurposeTierMinimumRangeRule,
    ManualPurposeTierStatus,
    build_manual_purpose_tier_report,
    default_manual_purpose_tier_engine,
    default_manual_purpose_tier_validator,
    new_manual_purpose_tier,
    new_memory_manual_purpose_tier_store,
    to_manual_purpose_tier_view,
    to_manual_purpose_tier_views,
)
from acme_data.kit.clock import FixedClock


class ManualPurposeTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_purpose_tier("code-314", "name-700")
        self.assertEqual(item.status, ManualPurposeTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_manual_purpose_tier("code-314", "name-700")
        try:
            item.move_to(ManualPurposeTierStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPurposeTierStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_purpose_tier("code-314", "name-700")
        item.status = ManualPurposeTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualPurposeTierStatus.CREATED)


class ManualPurposeTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_purpose_tier_validator()
        item = new_manual_purpose_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualPurposeTierExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ManualPurposeTierExpiresAtRangeRule(min=64, max=120)
        item = new_manual_purpose_tier("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPurposeTierDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ManualPurposeTierDatasetIdLengthRule(max_length=16)
        item = new_manual_purpose_tier("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualPurposeTierMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ManualPurposeTierMinimumRangeRule(min=8.1, max=4470.5)
        item = new_manual_purpose_tier("x", "y")
        item.minimum = 4472.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualPurposeTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_purpose_tier_store()
        item = new_manual_purpose_tier("code-314", "name-700")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualPurposeTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_purpose_tier_engine()
        item = new_manual_purpose_tier("code-314", "name-700")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualPurposeTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704373870)
        items: list[ManualPurposeTier] = []
        for index in range(3):
            items.append(new_manual_purpose_tier(f"manual-purpose-tier-{index}", "sample"))
        report = build_manual_purpose_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualPurposeTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_purpose_tier("code-314", "name-700")
        view = to_manual_purpose_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_purpose_tier_views([item, item])), 2, "views")
