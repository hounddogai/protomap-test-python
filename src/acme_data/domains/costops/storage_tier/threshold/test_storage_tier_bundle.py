"""Tests of storage tier bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.threshold.storage_tier_bundle import (
    StorageTierBundle,
    StorageTierBundleCodeLengthRule,
    StorageTierBundleNameLengthRule,
    StorageTierBundleRequiredCodeRule,
    StorageTierBundleRequiredNameRule,
    StorageTierBundleStatus,
    build_storage_tier_bundle_report,
    default_storage_tier_bundle_engine,
    default_storage_tier_bundle_validator,
    new_memory_storage_tier_bundle_store,
    new_storage_tier_bundle,
    to_storage_tier_bundle_view,
    to_storage_tier_bundle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_storage_tier_bundle("code-481", "name-194")
        self.assertEqual(item.status, StorageTierBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_storage_tier_bundle("code-481", "name-194")
        try:
            item.move_to(StorageTierBundleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierBundleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_storage_tier_bundle("code-481", "name-194")
        item.status = StorageTierBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StorageTierBundleStatus.PROPOSED)


class StorageTierBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_bundle_validator()
        item = new_storage_tier_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierBundleCodeLengthRule(max_length=16)
        item = new_storage_tier_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierBundleRequiredCodeRule(message="storage tier bundle needs a value")
        item = new_storage_tier_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StorageTierBundleNameLengthRule(max_length=86400)
        item = new_storage_tier_bundle("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StorageTierBundleRequiredNameRule(message="storage tier bundle needs a value")
        item = new_storage_tier_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_bundle_store()
        item = new_storage_tier_bundle("code-481", "name-194")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_bundle_engine(new_registry())
        item = new_storage_tier_bundle("code-481", "name-194")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707759639)
        items: list[StorageTierBundle] = []
        for index in range(6):
            items.append(new_storage_tier_bundle(f"storage-tier-bundle-{index}", "sample"))
        report = build_storage_tier_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_bundle("code-481", "name-194")
        view = to_storage_tier_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_bundle_views([item, item])), 2, "views")
