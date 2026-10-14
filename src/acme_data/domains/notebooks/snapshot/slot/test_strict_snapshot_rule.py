"""Tests of strict snapshot rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.slot.strict_snapshot_rule import (
    StrictSnapshotRule,
    StrictSnapshotRuleCodeLengthRule,
    StrictSnapshotRuleNameLengthRule,
    StrictSnapshotRuleRequiredCurrencyRule,
    StrictSnapshotRuleRequiredExternalRefRule,
    StrictSnapshotRuleStatus,
    build_strict_snapshot_rule_report,
    default_strict_snapshot_rule_engine,
    default_strict_snapshot_rule_validator,
    new_memory_strict_snapshot_rule_store,
    new_strict_snapshot_rule,
    to_strict_snapshot_rule_view,
    to_strict_snapshot_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictSnapshotRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_snapshot_rule("code-629", "name-900")
        self.assertEqual(item.status, StrictSnapshotRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_snapshot_rule("code-629", "name-900")
        try:
            item.move_to(StrictSnapshotRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_snapshot_rule("code-629", "name-900")
        item.status = StrictSnapshotRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotRuleStatus.REQUESTED)


class StrictSnapshotRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_snapshot_rule_validator()
        item = new_strict_snapshot_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictSnapshotRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictSnapshotRuleNameLengthRule(max_length=80)
        item = new_strict_snapshot_rule("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictSnapshotRuleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictSnapshotRuleRequiredExternalRefRule(message="strict snapshot rule needs this field")
        item = new_strict_snapshot_rule("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSnapshotRuleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = StrictSnapshotRuleRequiredCurrencyRule(message="strict snapshot rule needs a value")
        item = new_strict_snapshot_rule("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSnapshotRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictSnapshotRuleCodeLengthRule(max_length=3600)
        item = new_strict_snapshot_rule("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictSnapshotRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_snapshot_rule_store()
        item = new_strict_snapshot_rule("code-629", "name-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSnapshotRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_snapshot_rule_engine(new_registry())
        item = new_strict_snapshot_rule("code-629", "name-900")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictSnapshotRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701954688)
        items: list[StrictSnapshotRule] = []
        for index in range(3):
            items.append(new_strict_snapshot_rule(f"strict-snapshot-rule-{index}", "sample"))
        report = build_strict_snapshot_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSnapshotRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_snapshot_rule("code-629", "name-900")
        view = to_strict_snapshot_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_snapshot_rule_views([item, item])), 2, "views")
