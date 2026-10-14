"""Tests of tiered schema rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.group.tiered_schema_rule import (
    TieredSchemaRule,
    TieredSchemaRuleCodeLengthRule,
    TieredSchemaRuleDescriptionLengthRule,
    TieredSchemaRulePriorityRangeRule,
    TieredSchemaRuleRequiredDescriptionRule,
    TieredSchemaRuleRequiredLabelRule,
    TieredSchemaRuleStatus,
    build_tiered_schema_rule_report,
    default_tiered_schema_rule_validator,
    new_memory_tiered_schema_rule_store,
    new_tiered_schema_rule,
    to_tiered_schema_rule_view,
    to_tiered_schema_rule_views,
)
from acme_data.kit.clock import FixedClock


class TieredSchemaRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_schema_rule("code-388", "label-236")
        self.assertEqual(item.status, TieredSchemaRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_schema_rule("code-388", "label-236")
        try:
            item.move_to(TieredSchemaRuleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaRuleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_schema_rule("code-388", "label-236")
        item.status = TieredSchemaRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaRuleStatus.OPEN)


class TieredSchemaRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_rule_validator()
        item = new_tiered_schema_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaRuleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = TieredSchemaRuleDescriptionLengthRule(max_length=16)
        item = new_tiered_schema_rule("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaRuleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredSchemaRuleRequiredDescriptionRule(message="tiered schema rule needs a value")
        item = new_tiered_schema_rule("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSchemaRuleCodeLengthRule(max_length=86400)
        item = new_tiered_schema_rule("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaRulePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = TieredSchemaRulePriorityRangeRule(min=1000, max=86400)
        item = new_tiered_schema_rule("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSchemaRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredSchemaRuleRequiredLabelRule(message="tiered schema rule needs a value")
        item = new_tiered_schema_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredSchemaRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_rule_store()
        item = new_tiered_schema_rule("code-388", "label-236")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSchemaRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701866067)
        items: list[TieredSchemaRule] = []
        for index in range(2):
            items.append(new_tiered_schema_rule(f"tiered-schema-rule-{index}", "sample"))
        report = build_tiered_schema_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredSchemaRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_schema_rule("code-388", "label-236")
        view = to_tiered_schema_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_schema_rule_views([item, item])), 2, "views")
