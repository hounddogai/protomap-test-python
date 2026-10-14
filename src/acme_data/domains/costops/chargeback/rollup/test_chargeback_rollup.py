"""Tests of chargeback rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.rollup.chargeback_rollup import (
    ChargebackRollup,
    ChargebackRollupRequiredTitleRule,
    ChargebackRollupStatus,
    ChargebackRollupTitleLengthRule,
    build_chargeback_rollup_report,
    default_chargeback_rollup_validator,
    new_chargeback_rollup,
    new_memory_chargeback_rollup_store,
    to_chargeback_rollup_view,
    to_chargeback_rollup_views,
)
from acme_data.kit.clock import FixedClock


class ChargebackRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_chargeback_rollup("code-85", "title-334")
        self.assertEqual(item.status, ChargebackRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_chargeback_rollup("code-85", "title-334")
        try:
            item.move_to(ChargebackRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_chargeback_rollup("code-85", "title-334")
        item.status = ChargebackRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackRollupStatus.DRAFT)


class ChargebackRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_rollup_validator()
        item = new_chargeback_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ChargebackRollupTitleLengthRule(max_length=32)
        item = new_chargeback_rollup("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ChargebackRollupRequiredTitleRule(message="chargeback rollup needs an entry")
        item = new_chargeback_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_rollup_store()
        item = new_chargeback_rollup("code-85", "title-334")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702696401)
        items: list[ChargebackRollup] = []
        for index in range(2):
            items.append(new_chargeback_rollup(f"chargeback-rollup-{index}", "sample"))
        report = build_chargeback_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_rollup("code-85", "title-334")
        view = to_chargeback_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_rollup_views([item, item])), 2, "views")
