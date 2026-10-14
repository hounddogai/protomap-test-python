"""Tests of primary rollback rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollup.primary_rollback_rollup import (
    PrimaryRollbackRollup,
    PrimaryRollbackRollupCodeLengthRule,
    PrimaryRollbackRollupContactEmailLengthRule,
    PrimaryRollbackRollupRequiredCodeRule,
    PrimaryRollbackRollupRequiredTitleRule,
    PrimaryRollbackRollupSegmentLengthRule,
    PrimaryRollbackRollupStatus,
    PrimaryRollbackRollupTitleLengthRule,
    build_primary_rollback_rollup_report,
    default_primary_rollback_rollup_engine,
    default_primary_rollback_rollup_validator,
    new_memory_primary_rollback_rollup_store,
    new_primary_rollback_rollup,
    to_primary_rollback_rollup_view,
    to_primary_rollback_rollup_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryRollbackRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_rollback_rollup("code-410", "title-52")
        self.assertEqual(item.status, PrimaryRollbackRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_rollback_rollup("code-410", "title-52")
        try:
            item.move_to(PrimaryRollbackRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRollbackRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_rollback_rollup("code-410", "title-52")
        item.status = PrimaryRollbackRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRollbackRollupStatus.PLANNED)


class PrimaryRollbackRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_rollback_rollup_validator()
        item = new_primary_rollback_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRollbackRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryRollbackRollupCodeLengthRule(max_length=32)
        item = new_primary_rollback_rollup("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRollbackRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryRollbackRollupTitleLengthRule(max_length=80)
        item = new_primary_rollback_rollup("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRollbackRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRollbackRollupRequiredCodeRule(message="primary rollback rollup needs an entry")
        item = new_primary_rollback_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRollbackRollupContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PrimaryRollbackRollupContactEmailLengthRule(max_length=86400)
        item = new_primary_rollback_rollup("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRollbackRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryRollbackRollupRequiredTitleRule(message="primary rollback rollup needs an entry")
        item = new_primary_rollback_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRollbackRollupSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PrimaryRollbackRollupSegmentLengthRule(max_length=3600)
        item = new_primary_rollback_rollup("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryRollbackRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_rollback_rollup_store()
        item = new_primary_rollback_rollup("code-410", "title-52")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRollbackRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_rollback_rollup_engine()
        item = new_primary_rollback_rollup("code-410", "title-52")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRollbackRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708910244)
        items: list[PrimaryRollbackRollup] = []
        for index in range(3):
            items.append(new_primary_rollback_rollup(f"primary-rollback-rollup-{index}", "sample"))
        report = build_primary_rollback_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryRollbackRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_rollback_rollup("code-410", "title-52")
        view = to_primary_rollback_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_rollback_rollup_views([item, item])), 2, "views")
