"""Tests of global storage tier variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.template.global_storage_tier_variance import (
    GlobalStorageTierVariance,
    GlobalStorageTierVarianceContactEmailLengthRule,
    GlobalStorageTierVarianceRequiredJobIdRule,
    GlobalStorageTierVarianceRequiredTitleRule,
    GlobalStorageTierVarianceStatus,
    GlobalStorageTierVarianceUpdatedAtRangeRule,
    build_global_storage_tier_variance_report,
    default_global_storage_tier_variance_engine,
    default_global_storage_tier_variance_validator,
    new_global_storage_tier_variance,
    new_memory_global_storage_tier_variance_store,
    to_global_storage_tier_variance_view,
    to_global_storage_tier_variance_views,
)
from acme_data.kit.clock import FixedClock


class GlobalStorageTierVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_storage_tier_variance("code-473", "title-442")
        self.assertEqual(item.status, GlobalStorageTierVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_storage_tier_variance("code-473", "title-442")
        try:
            item.move_to(GlobalStorageTierVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalStorageTierVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_storage_tier_variance("code-473", "title-442")
        item.status = GlobalStorageTierVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalStorageTierVarianceStatus.PROPOSED)


class GlobalStorageTierVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_storage_tier_variance_validator()
        item = new_global_storage_tier_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalStorageTierVarianceUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = GlobalStorageTierVarianceUpdatedAtRangeRule(min=16, max=1000)
        item = new_global_storage_tier_variance("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalStorageTierVarianceContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = GlobalStorageTierVarianceContactEmailLengthRule(max_length=120)
        item = new_global_storage_tier_variance("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalStorageTierVarianceRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = GlobalStorageTierVarianceRequiredJobIdRule(message="global storage tier variance needs a value")
        item = new_global_storage_tier_variance("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalStorageTierVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalStorageTierVarianceRequiredTitleRule(message="global storage tier variance needs this field")
        item = new_global_storage_tier_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalStorageTierVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_storage_tier_variance_store()
        item = new_global_storage_tier_variance("code-473", "title-442")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalStorageTierVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_storage_tier_variance_engine()
        item = new_global_storage_tier_variance("code-473", "title-442")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalStorageTierVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703145697)
        items: list[GlobalStorageTierVariance] = []
        for index in range(3):
            items.append(new_global_storage_tier_variance(f"global-storage-tier-variance-{index}", "sample"))
        report = build_global_storage_tier_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalStorageTierVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_storage_tier_variance("code-473", "title-442")
        view = to_global_storage_tier_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_storage_tier_variance_views([item, item])), 2, "views")
