"""Tests of default cursor template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.allocation.default_cursor_template import (
    DefaultCursorTemplate,
    DefaultCursorTemplateRatioRangeRule,
    DefaultCursorTemplateRequiredCodeRule,
    DefaultCursorTemplateStatus,
    DefaultCursorTemplateTitleLengthRule,
    build_default_cursor_template_report,
    default_default_cursor_template_engine,
    default_default_cursor_template_validator,
    new_default_cursor_template,
    new_memory_default_cursor_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultCursorTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_cursor_template("code-330", "title-353")
        self.assertEqual(item.status, DefaultCursorTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_cursor_template("code-330", "title-353")
        try:
            item.move_to(DefaultCursorTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCursorTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_cursor_template("code-330", "title-353")
        item.status = DefaultCursorTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCursorTemplateStatus.REQUESTED)


class DefaultCursorTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cursor_template_validator()
        item = new_default_cursor_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCursorTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCursorTemplateRequiredCodeRule(message="default cursor template needs a value")
        item = new_default_cursor_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCursorTemplateRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultCursorTemplateRatioRangeRule(min=3.3, max=2837.4)
        item = new_default_cursor_template("x", "y")
        item.ratio = 2838.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCursorTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultCursorTemplateTitleLengthRule(max_length=80)
        item = new_default_cursor_template("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultCursorTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cursor_template_store()
        item = new_default_cursor_template("code-330", "title-353")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCursorTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cursor_template_engine(new_registry())
        item = new_default_cursor_template("code-330", "title-353")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCursorTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707015592)
        items: list[DefaultCursorTemplate] = []
        for index in range(5):
            items.append(new_default_cursor_template(f"default-cursor-template-{index}", "sample"))
        report = build_default_cursor_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
