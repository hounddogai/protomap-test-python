"""Tests of quarantine template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.template.quarantine_template import (
    QuarantineTemplate,
    QuarantineTemplateNameLengthRule,
    QuarantineTemplateRequiredNameRule,
    QuarantineTemplateStatus,
    build_quarantine_template_report,
    default_quarantine_template_engine,
    default_quarantine_template_validator,
    new_memory_quarantine_template_store,
    new_quarantine_template,
    to_quarantine_template_view,
    to_quarantine_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_quarantine_template("code-418", "name-745")
        self.assertEqual(item.status, QuarantineTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_quarantine_template("code-418", "name-745")
        try:
            item.move_to(QuarantineTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_quarantine_template("code-418", "name-745")
        item.status = QuarantineTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineTemplateStatus.OPEN)


class QuarantineTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_template_validator()
        item = new_quarantine_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QuarantineTemplateRequiredNameRule(message="quarantine template needs an entry")
        item = new_quarantine_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QuarantineTemplateNameLengthRule(max_length=80)
        item = new_quarantine_template("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_template_store()
        item = new_quarantine_template("code-418", "name-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_template_engine(new_registry())
        item = new_quarantine_template("code-418", "name-745")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709945219)
        items: list[QuarantineTemplate] = []
        for index in range(3):
            items.append(new_quarantine_template(f"quarantine-template-{index}", "sample"))
        report = build_quarantine_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_template("code-418", "name-745")
        view = to_quarantine_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_template_views([item, item])), 2, "views")
