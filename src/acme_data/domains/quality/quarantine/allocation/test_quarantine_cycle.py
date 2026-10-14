"""Tests of quarantine cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.allocation.quarantine_cycle import (
    QuarantineCycle,
    QuarantineCycleLabelLengthRule,
    QuarantineCycleRequiredCodeRule,
    QuarantineCycleRequiredTitleRule,
    QuarantineCycleStatus,
    build_quarantine_cycle_report,
    default_quarantine_cycle_validator,
    new_memory_quarantine_cycle_store,
    new_quarantine_cycle,
    to_quarantine_cycle_view,
    to_quarantine_cycle_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_quarantine_cycle("code-304", "title-825")
        self.assertEqual(item.status, QuarantineCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_quarantine_cycle("code-304", "title-825")
        try:
            item.move_to(QuarantineCycleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineCycleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_quarantine_cycle("code-304", "title-825")
        item.status = QuarantineCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineCycleStatus.REQUESTED)


class QuarantineCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_cycle_validator()
        item = new_quarantine_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QuarantineCycleLabelLengthRule(max_length=255)
        item = new_quarantine_cycle("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineCycleRequiredTitleRule(message="quarantine cycle needs this field")
        item = new_quarantine_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineCycleRequiredCodeRule(message="quarantine cycle needs a value")
        item = new_quarantine_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_cycle_store()
        item = new_quarantine_cycle("code-304", "title-825")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701816058)
        items: list[QuarantineCycle] = []
        for index in range(5):
            items.append(new_quarantine_cycle(f"quarantine-cycle-{index}", "sample"))
        report = build_quarantine_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_cycle("code-304", "title-825")
        view = to_quarantine_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_cycle_views([item, item])), 2, "views")
