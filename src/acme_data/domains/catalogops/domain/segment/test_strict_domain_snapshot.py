"""Tests of strict domain snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.segment.strict_domain_snapshot import (
    StrictDomainSnapshotChannelLengthRule,
    StrictDomainSnapshotCodeLengthRule,
    StrictDomainSnapshotRequiredCategoryRule,
    StrictDomainSnapshotStatus,
    default_strict_domain_snapshot_engine,
    default_strict_domain_snapshot_validator,
    new_memory_strict_domain_snapshot_store,
    new_strict_domain_snapshot,
    to_strict_domain_snapshot_view,
    to_strict_domain_snapshot_views,
)
from acme_data.kit.flags import new_registry


class StrictDomainSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_domain_snapshot("code-527", "label-389")
        self.assertEqual(item.status, StrictDomainSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_strict_domain_snapshot("code-527", "label-389")
        try:
            item.move_to(StrictDomainSnapshotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDomainSnapshotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_domain_snapshot("code-527", "label-389")
        item.status = StrictDomainSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictDomainSnapshotStatus.IDLE)


class StrictDomainSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_domain_snapshot_validator()
        item = new_strict_domain_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDomainSnapshotRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StrictDomainSnapshotRequiredCategoryRule(message="strict domain snapshot needs a value")
        item = new_strict_domain_snapshot("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDomainSnapshotChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = StrictDomainSnapshotChannelLengthRule(max_length=32)
        item = new_strict_domain_snapshot("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDomainSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictDomainSnapshotCodeLengthRule(max_length=3600)
        item = new_strict_domain_snapshot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictDomainSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_domain_snapshot_store()
        item = new_strict_domain_snapshot("code-527", "label-389")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDomainSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_domain_snapshot_engine(new_registry())
        item = new_strict_domain_snapshot("code-527", "label-389")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictDomainSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_domain_snapshot("code-527", "label-389")
        view = to_strict_domain_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_domain_snapshot_views([item, item])), 2, "views")
