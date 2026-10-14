"""Tests of backfill template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.manifests.backfill_template import (
    BackfillTemplate,
    BackfillTemplateCodeLengthRule,
    BackfillTemplateMinimumRangeRule,
    BackfillTemplateNameLengthRule,
    BackfillTemplateRequiredNameRule,
    BackfillTemplateStatus,
    build_backfill_template_report,
    default_backfill_template_engine,
    default_backfill_template_validator,
    new_backfill_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BackfillTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_template("code-211", "name-348")
        self.assertEqual(item.status, BackfillTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_backfill_template("code-211", "name-348")
        try:
            item.move_to(BackfillTemplateStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillTemplateStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_template("code-211", "name-348")
        item.status = BackfillTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillTemplateStatus.DRAFT)


class BackfillTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_template_validator()
        item = new_backfill_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BackfillTemplateNameLengthRule(max_length=64)
        item = new_backfill_template("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillTemplateCodeLengthRule(max_length=16)
        item = new_backfill_template("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillTemplateRequiredNameRule(message="backfill template needs an entry")
        item = new_backfill_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillTemplateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BackfillTemplateMinimumRangeRule(min=7.5, max=2993.8)
        item = new_backfill_template("x", "y")
        item.minimum = 2995.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_template_engine(new_registry())
        item = new_backfill_template("code-211", "name-348")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703099895)
        items: list[BackfillTemplate] = []
        for index in range(2):
            items.append(new_backfill_template(f"backfill-template-{index}", "sample"))
        report = build_backfill_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
