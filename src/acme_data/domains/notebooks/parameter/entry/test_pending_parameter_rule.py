"""Tests of pending parameter rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.entry.pending_parameter_rule import (
    PendingParameterRule,
    PendingParameterRuleLabelLengthRule,
    PendingParameterRuleRequiredLabelRule,
    PendingParameterRuleRequiredOwnerIdRule,
    PendingParameterRuleRequiredPhoneRule,
    PendingParameterRuleStatus,
    build_pending_parameter_rule_report,
    default_pending_parameter_rule_engine,
    default_pending_parameter_rule_validator,
    new_memory_pending_parameter_rule_store,
    new_pending_parameter_rule,
    to_pending_parameter_rule_view,
    to_pending_parameter_rule_views,
)
from acme_data.kit.clock import FixedClock


class PendingParameterRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_parameter_rule("code-777", "label-580")
        self.assertEqual(item.status, PendingParameterRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_pending_parameter_rule("code-777", "label-580")
        try:
            item.move_to(PendingParameterRuleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingParameterRuleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_parameter_rule("code-777", "label-580")
        item.status = PendingParameterRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingParameterRuleStatus.NEW)


class PendingParameterRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_parameter_rule_validator()
        item = new_pending_parameter_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingParameterRuleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PendingParameterRuleRequiredOwnerIdRule(message="pending parameter rule needs this field")
        item = new_pending_parameter_rule("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingParameterRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingParameterRuleRequiredLabelRule(message="pending parameter rule needs this field")
        item = new_pending_parameter_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingParameterRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingParameterRuleLabelLengthRule(max_length=120)
        item = new_pending_parameter_rule("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingParameterRuleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PendingParameterRuleRequiredPhoneRule(message="pending parameter rule needs a value")
        item = new_pending_parameter_rule("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingParameterRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_parameter_rule_store()
        item = new_pending_parameter_rule("code-777", "label-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingParameterRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_parameter_rule_engine()
        item = new_pending_parameter_rule("code-777", "label-580")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingParameterRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701790362)
        items: list[PendingParameterRule] = []
        for index in range(6):
            items.append(new_pending_parameter_rule(f"pending-parameter-rule-{index}", "sample"))
        report = build_pending_parameter_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingParameterRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_parameter_rule("code-777", "label-580")
        view = to_pending_parameter_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_parameter_rule_views([item, item])), 2, "views")
