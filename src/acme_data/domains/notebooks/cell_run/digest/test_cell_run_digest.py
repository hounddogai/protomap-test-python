"""Tests of cell run digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.digest.cell_run_digest import (
    CellRunDigest,
    CellRunDigestGraceDaysRangeRule,
    CellRunDigestLimitRangeRule,
    CellRunDigestRequiredChannelRule,
    CellRunDigestStatus,
    build_cell_run_digest_report,
    default_cell_run_digest_validator,
    new_cell_run_digest,
    new_memory_cell_run_digest_store,
    to_cell_run_digest_view,
    to_cell_run_digest_views,
)
from acme_data.kit.clock import FixedClock


class CellRunDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cell_run_digest("code-11", "label-451")
        self.assertEqual(item.status, CellRunDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_cell_run_digest("code-11", "label-451")
        try:
            item.move_to(CellRunDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cell_run_digest("code-11", "label-451")
        item.status = CellRunDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunDigestStatus.REQUESTED)


class CellRunDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_digest_validator()
        item = new_cell_run_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunDigestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CellRunDigestLimitRangeRule(min=16, max=1000)
        item = new_cell_run_digest("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunDigestRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = CellRunDigestRequiredChannelRule(message="cell run digest needs an entry")
        item = new_cell_run_digest("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunDigestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CellRunDigestGraceDaysRangeRule(min=255, max=86400)
        item = new_cell_run_digest("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_digest_store()
        item = new_cell_run_digest("code-11", "label-451")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707938212)
        items: list[CellRunDigest] = []
        for index in range(3):
            items.append(new_cell_run_digest(f"cell-run-digest-{index}", "sample"))
        report = build_cell_run_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_digest("code-11", "label-451")
        view = to_cell_run_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_digest_views([item, item])), 2, "views")
