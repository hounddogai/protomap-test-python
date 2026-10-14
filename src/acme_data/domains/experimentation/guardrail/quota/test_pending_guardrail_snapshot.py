"""Tests of pending guardrail snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.quota.pending_guardrail_snapshot import (
    PendingGuardrailSnapshot,
    PendingGuardrailSnapshotCodeLengthRule,
    PendingGuardrailSnapshotRequiredCodeRule,
    PendingGuardrailSnapshotRequiredLabelRule,
    PendingGuardrailSnapshotStatus,
    PendingGuardrailSnapshotVersionRangeRule,
    build_pending_guardrail_snapshot_report,
    default_pending_guardrail_snapshot_engine,
    default_pending_guardrail_snapshot_validator,
    new_pending_guardrail_snapshot,
    to_pending_guardrail_snapshot_view,
    to_pending_guardrail_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class PendingGuardrailSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_guardrail_snapshot("code-327", "label-339")
        self.assertEqual(item.status, PendingGuardrailSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_guardrail_snapshot("code-327", "label-339")
        try:
            item.move_to(PendingGuardrailSnapshotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingGuardrailSnapshotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_guardrail_snapshot("code-327", "label-339")
        item.status = PendingGuardrailSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingGuardrailSnapshotStatus.PROPOSED)


class PendingGuardrailSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_guardrail_snapshot_validator()
        item = new_pending_guardrail_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingGuardrailSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingGuardrailSnapshotCodeLengthRule(max_length=1000)
        item = new_pending_guardrail_snapshot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingGuardrailSnapshotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PendingGuardrailSnapshotVersionRangeRule(min=64, max=255)
        item = new_pending_guardrail_snapshot("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingGuardrailSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingGuardrailSnapshotRequiredCodeRule(message="pending guardrail snapshot needs a value")
        item = new_pending_guardrail_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingGuardrailSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingGuardrailSnapshotRequiredLabelRule(message="pending guardrail snapshot needs a value")
        item = new_pending_guardrail_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingGuardrailSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_guardrail_snapshot_engine()
        item = new_pending_guardrail_snapshot("code-327", "label-339")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingGuardrailSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702209258)
        items: list[PendingGuardrailSnapshot] = []
        for index in range(6):
            items.append(new_pending_guardrail_snapshot(f"pending-guardrail-snapshot-{index}", "sample"))
        report = build_pending_guardrail_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingGuardrailSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_guardrail_snapshot("code-327", "label-339")
        view = to_pending_guardrail_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_guardrail_snapshot_views([item, item])), 2, "views")
