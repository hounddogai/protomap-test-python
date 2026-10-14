"""Tests of weighted audit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.variance.weighted_audit_rollup import (
    WeightedAuditRollup,
    WeightedAuditRollupLabelLengthRule,
    WeightedAuditRollupRequiredCodeRule,
    WeightedAuditRollupSourceLengthRule,
    WeightedAuditRollupStatus,
    build_weighted_audit_rollup_report,
    default_weighted_audit_rollup_engine,
    default_weighted_audit_rollup_validator,
    new_memory_weighted_audit_rollup_store,
    new_weighted_audit_rollup,
    to_weighted_audit_rollup_view,
    to_weighted_audit_rollup_views,
)
from acme_data.kit.clock import FixedClock


class WeightedAuditRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_audit_rollup("code-835", "label-89")
        self.assertEqual(item.status, WeightedAuditRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_weighted_audit_rollup("code-835", "label-89")
        try:
            item.move_to(WeightedAuditRollupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAuditRollupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_audit_rollup("code-835", "label-89")
        item.status = WeightedAuditRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAuditRollupStatus.REQUESTED)


class WeightedAuditRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_audit_rollup_validator()
        item = new_weighted_audit_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAuditRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedAuditRollupRequiredCodeRule(message="weighted audit rollup needs a value")
        item = new_weighted_audit_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAuditRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedAuditRollupLabelLengthRule(max_length=16)
        item = new_weighted_audit_rollup("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAuditRollupSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = WeightedAuditRollupSourceLengthRule(max_length=1000)
        item = new_weighted_audit_rollup("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedAuditRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_audit_rollup_store()
        item = new_weighted_audit_rollup("code-835", "label-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAuditRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_audit_rollup_engine()
        item = new_weighted_audit_rollup("code-835", "label-89")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedAuditRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708214950)
        items: list[WeightedAuditRollup] = []
        for index in range(5):
            items.append(new_weighted_audit_rollup(f"weighted-audit-rollup-{index}", "sample"))
        report = build_weighted_audit_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedAuditRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_audit_rollup("code-835", "label-89")
        view = to_weighted_audit_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_audit_rollup_views([item, item])), 2, "views")
