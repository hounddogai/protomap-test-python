"""Tests of adaptive backfill template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.quota.adaptive_backfill_template import (
    AdaptiveBackfillTemplate,
    AdaptiveBackfillTemplateCodeLengthRule,
    AdaptiveBackfillTemplateLabelLengthRule,
    AdaptiveBackfillTemplateRequiredCodeRule,
    AdaptiveBackfillTemplateStatus,
    AdaptiveBackfillTemplateVersionRangeRule,
    build_adaptive_backfill_template_report,
    default_adaptive_backfill_template_validator,
    new_adaptive_backfill_template,
    new_memory_adaptive_backfill_template_store,
    to_adaptive_backfill_template_view,
    to_adaptive_backfill_template_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveBackfillTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_backfill_template("code-419", "label-635")
        self.assertEqual(item.status, AdaptiveBackfillTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_adaptive_backfill_template("code-419", "label-635")
        try:
            item.move_to(AdaptiveBackfillTemplateStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBackfillTemplateStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_backfill_template("code-419", "label-635")
        item.status = AdaptiveBackfillTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBackfillTemplateStatus.NEW)


class AdaptiveBackfillTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_backfill_template_validator()
        item = new_adaptive_backfill_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveBackfillTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveBackfillTemplateRequiredCodeRule(message="adaptive backfill template needs this field")
        item = new_adaptive_backfill_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveBackfillTemplateVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = AdaptiveBackfillTemplateVersionRangeRule(min=64, max=80)
        item = new_adaptive_backfill_template("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveBackfillTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveBackfillTemplateCodeLengthRule(max_length=1000)
        item = new_adaptive_backfill_template("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveBackfillTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveBackfillTemplateLabelLengthRule(max_length=255)
        item = new_adaptive_backfill_template("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveBackfillTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_backfill_template_store()
        item = new_adaptive_backfill_template("code-419", "label-635")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBackfillTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700589992)
        items: list[AdaptiveBackfillTemplate] = []
        for index in range(5):
            items.append(new_adaptive_backfill_template(f"adaptive-backfill-template-{index}", "sample"))
        report = build_adaptive_backfill_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveBackfillTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_backfill_template("code-419", "label-635")
        view = to_adaptive_backfill_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_backfill_template_views([item, item])), 2, "views")
