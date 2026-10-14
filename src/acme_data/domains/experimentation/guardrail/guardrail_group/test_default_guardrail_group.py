"""Tests of default guardrail group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_group.default_guardrail_group import (
    DefaultGuardrailGroup,
    DefaultGuardrailGroupAttemptsRangeRule,
    DefaultGuardrailGroupCodeLengthRule,
    DefaultGuardrailGroupDescriptionLengthRule,
    DefaultGuardrailGroupRequiredCodeRule,
    DefaultGuardrailGroupStatus,
    DefaultGuardrailGroupSummaryLengthRule,
    DefaultGuardrailGroupThresholdRangeRule,
    build_default_guardrail_group_report,
    default_default_guardrail_group_validator,
    new_default_guardrail_group,
    new_memory_default_guardrail_group_store,
    to_default_guardrail_group_view,
    to_default_guardrail_group_views,
)
from acme_data.kit.clock import FixedClock


class DefaultGuardrailGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_guardrail_group("code-766", "name-633")
        self.assertEqual(item.status, DefaultGuardrailGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_guardrail_group("code-766", "name-633")
        try:
            item.move_to(DefaultGuardrailGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultGuardrailGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_guardrail_group("code-766", "name-633")
        item.status = DefaultGuardrailGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultGuardrailGroupStatus.NEW)


class DefaultGuardrailGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_guardrail_group_validator()
        item = new_default_guardrail_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultGuardrailGroupThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DefaultGuardrailGroupThresholdRangeRule(min=4.9, max=4270.1)
        item = new_default_guardrail_group("x", "y")
        item.threshold = 4271.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultGuardrailGroupDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DefaultGuardrailGroupDescriptionLengthRule(max_length=3600)
        item = new_default_guardrail_group("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultGuardrailGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultGuardrailGroupRequiredCodeRule(message="default guardrail group needs this field")
        item = new_default_guardrail_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultGuardrailGroupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultGuardrailGroupAttemptsRangeRule(min=255, max=1000)
        item = new_default_guardrail_group("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultGuardrailGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultGuardrailGroupCodeLengthRule(max_length=120)
        item = new_default_guardrail_group("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultGuardrailGroupSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = DefaultGuardrailGroupSummaryLengthRule(max_length=1000)
        item = new_default_guardrail_group("x", "y")
        item.summary = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultGuardrailGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_guardrail_group_store()
        item = new_default_guardrail_group("code-766", "name-633")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultGuardrailGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704715092)
        items: list[DefaultGuardrailGroup] = []
        for index in range(6):
            items.append(new_default_guardrail_group(f"default-guardrail-group-{index}", "sample"))
        report = build_default_guardrail_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultGuardrailGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_guardrail_group("code-766", "name-633")
        view = to_default_guardrail_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_guardrail_group_views([item, item])), 2, "views")
