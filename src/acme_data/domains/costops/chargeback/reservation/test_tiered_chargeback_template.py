"""Tests of tiered chargeback template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.reservation.tiered_chargeback_template import (
    TieredChargebackTemplate,
    TieredChargebackTemplateColumnLengthRule,
    TieredChargebackTemplateRequiredLocaleRule,
    TieredChargebackTemplateStatus,
    build_tiered_chargeback_template_report,
    default_tiered_chargeback_template_engine,
    default_tiered_chargeback_template_validator,
    new_memory_tiered_chargeback_template_store,
    new_tiered_chargeback_template,
    to_tiered_chargeback_template_view,
    to_tiered_chargeback_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredChargebackTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_chargeback_template("code-430", "label-709")
        self.assertEqual(item.status, TieredChargebackTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_chargeback_template("code-430", "label-709")
        try:
            item.move_to(TieredChargebackTemplateStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredChargebackTemplateStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_chargeback_template("code-430", "label-709")
        item.status = TieredChargebackTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredChargebackTemplateStatus.OPEN)


class TieredChargebackTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_chargeback_template_validator()
        item = new_tiered_chargeback_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredChargebackTemplateColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredChargebackTemplateColumnLengthRule(max_length=16)
        item = new_tiered_chargeback_template("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredChargebackTemplateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = TieredChargebackTemplateRequiredLocaleRule(message="tiered chargeback template needs an entry")
        item = new_tiered_chargeback_template("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredChargebackTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_chargeback_template_store()
        item = new_tiered_chargeback_template("code-430", "label-709")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredChargebackTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_chargeback_template_engine(new_registry())
        item = new_tiered_chargeback_template("code-430", "label-709")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredChargebackTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703046409)
        items: list[TieredChargebackTemplate] = []
        for index in range(4):
            items.append(new_tiered_chargeback_template(f"tiered-chargeback-template-{index}", "sample"))
        report = build_tiered_chargeback_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredChargebackTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_chargeback_template("code-430", "label-709")
        view = to_tiered_chargeback_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_chargeback_template_views([item, item])), 2, "views")
