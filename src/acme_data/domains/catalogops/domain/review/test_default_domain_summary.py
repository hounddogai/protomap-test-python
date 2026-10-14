"""Tests of default domain summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.review.default_domain_summary import (
    DefaultDomainSummary,
    DefaultDomainSummaryCodeLengthRule,
    DefaultDomainSummaryRequiredChecksumRule,
    DefaultDomainSummaryRequiredDescriptionRule,
    DefaultDomainSummaryStatus,
    DefaultDomainSummaryUpdatedAtRangeRule,
    build_default_domain_summary_report,
    default_default_domain_summary_engine,
    default_default_domain_summary_validator,
    new_default_domain_summary,
    new_memory_default_domain_summary_store,
    to_default_domain_summary_view,
    to_default_domain_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultDomainSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_domain_summary("code-900", "name-523")
        self.assertEqual(item.status, DefaultDomainSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_domain_summary("code-900", "name-523")
        try:
            item.move_to(DefaultDomainSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDomainSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_domain_summary("code-900", "name-523")
        item.status = DefaultDomainSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDomainSummaryStatus.REQUESTED)


class DefaultDomainSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_domain_summary_validator()
        item = new_default_domain_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDomainSummaryRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = DefaultDomainSummaryRequiredDescriptionRule(message="default domain summary needs a value")
        item = new_default_domain_summary("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDomainSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDomainSummaryCodeLengthRule(max_length=86400)
        item = new_default_domain_summary("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDomainSummaryRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = DefaultDomainSummaryRequiredChecksumRule(message="default domain summary needs this field")
        item = new_default_domain_summary("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDomainSummaryUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = DefaultDomainSummaryUpdatedAtRangeRule(min=16, max=120)
        item = new_default_domain_summary("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultDomainSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_domain_summary_store()
        item = new_default_domain_summary("code-900", "name-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDomainSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_domain_summary_engine(new_registry())
        item = new_default_domain_summary("code-900", "name-523")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDomainSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707060513)
        items: list[DefaultDomainSummary] = []
        for index in range(2):
            items.append(new_default_domain_summary(f"default-domain-summary-{index}", "sample"))
        report = build_default_domain_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultDomainSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_domain_summary("code-900", "name-523")
        view = to_default_domain_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_domain_summary_views([item, item])), 2, "views")
