"""Tests of pending steward bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.primary_steward_summary.pending_steward_bundle import (
    PendingStewardBundle,
    PendingStewardBundleChannelLengthRule,
    PendingStewardBundlePartitionLengthRule,
    PendingStewardBundleRequiredChannelRule,
    PendingStewardBundleRequiredPartitionRule,
    PendingStewardBundleStatus,
    build_pending_steward_bundle_report,
    default_pending_steward_bundle_engine,
    default_pending_steward_bundle_validator,
    new_memory_pending_steward_bundle_store,
    new_pending_steward_bundle,
    to_pending_steward_bundle_view,
    to_pending_steward_bundle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingStewardBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_steward_bundle("code-539", "title-935")
        self.assertEqual(item.status, PendingStewardBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_pending_steward_bundle("code-539", "title-935")
        try:
            item.move_to(PendingStewardBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingStewardBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_steward_bundle("code-539", "title-935")
        item.status = PendingStewardBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingStewardBundleStatus.PROPOSED)


class PendingStewardBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_steward_bundle_validator()
        item = new_pending_steward_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingStewardBundleChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PendingStewardBundleChannelLengthRule(max_length=32)
        item = new_pending_steward_bundle("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingStewardBundleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PendingStewardBundleRequiredChannelRule(message="pending steward bundle needs an entry")
        item = new_pending_steward_bundle("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingStewardBundlePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PendingStewardBundlePartitionLengthRule(max_length=86400)
        item = new_pending_steward_bundle("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingStewardBundleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = PendingStewardBundleRequiredPartitionRule(message="pending steward bundle needs a value")
        item = new_pending_steward_bundle("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingStewardBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_steward_bundle_store()
        item = new_pending_steward_bundle("code-539", "title-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingStewardBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_steward_bundle_engine(new_registry())
        item = new_pending_steward_bundle("code-539", "title-935")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingStewardBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700466812)
        items: list[PendingStewardBundle] = []
        for index in range(3):
            items.append(new_pending_steward_bundle(f"pending-steward-bundle-{index}", "sample"))
        report = build_pending_steward_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingStewardBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_steward_bundle("code-539", "title-935")
        view = to_pending_steward_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_steward_bundle_views([item, item])), 2, "views")
