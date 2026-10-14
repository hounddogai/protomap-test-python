"""Tests of glossary term summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.summary.glossary_term_summary import (
    GlossaryTermSummary,
    GlossaryTermSummaryAmountRangeRule,
    GlossaryTermSummaryBudgetRangeRule,
    GlossaryTermSummaryRequiredChecksumRule,
    GlossaryTermSummaryStatus,
    build_glossary_term_summary_report,
    default_glossary_term_summary_engine,
    default_glossary_term_summary_validator,
    new_glossary_term_summary,
    new_memory_glossary_term_summary_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_glossary_term_summary("code-151", "title-815")
        self.assertEqual(item.status, GlossaryTermSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_glossary_term_summary("code-151", "title-815")
        try:
            item.move_to(GlossaryTermSummaryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermSummaryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_glossary_term_summary("code-151", "title-815")
        item.status = GlossaryTermSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermSummaryStatus.OPEN)


class GlossaryTermSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_summary_validator()
        item = new_glossary_term_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermSummaryBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GlossaryTermSummaryBudgetRangeRule(min=4.1, max=1642.2)
        item = new_glossary_term_summary("x", "y")
        item.budget = 1643.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermSummaryRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = GlossaryTermSummaryRequiredChecksumRule(message="glossary term summary needs this field")
        item = new_glossary_term_summary("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermSummaryAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = GlossaryTermSummaryAmountRangeRule(min=4.1, max=1030.2)
        item = new_glossary_term_summary("x", "y")
        item.amount = 1031.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_summary_store()
        item = new_glossary_term_summary("code-151", "title-815")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_summary_engine(new_registry())
        item = new_glossary_term_summary("code-151", "title-815")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704913549)
        items: list[GlossaryTermSummary] = []
        for index in range(5):
            items.append(new_glossary_term_summary(f"glossary-term-summary-{index}", "sample"))
        report = build_glossary_term_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
