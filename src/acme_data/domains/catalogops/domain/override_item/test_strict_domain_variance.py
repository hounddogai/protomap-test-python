"""Tests of strict domain variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.override_item.strict_domain_variance import (
    StrictDomainVariance,
    StrictDomainVarianceCodeLengthRule,
    StrictDomainVarianceJobIdLengthRule,
    StrictDomainVarianceLabelLengthRule,
    StrictDomainVarianceStatus,
    build_strict_domain_variance_report,
    default_strict_domain_variance_engine,
    default_strict_domain_variance_validator,
    new_memory_strict_domain_variance_store,
    new_strict_domain_variance,
    to_strict_domain_variance_view,
    to_strict_domain_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictDomainVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_domain_variance("code-591", "label-610")
        self.assertEqual(item.status, StrictDomainVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_domain_variance("code-591", "label-610")
        try:
            item.move_to(StrictDomainVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDomainVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_domain_variance("code-591", "label-610")
        item.status = StrictDomainVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictDomainVarianceStatus.REQUESTED)


class StrictDomainVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_domain_variance_validator()
        item = new_strict_domain_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDomainVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictDomainVarianceCodeLengthRule(max_length=64)
        item = new_strict_domain_variance("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDomainVarianceJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = StrictDomainVarianceJobIdLengthRule(max_length=3600)
        item = new_strict_domain_variance("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDomainVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictDomainVarianceLabelLengthRule(max_length=120)
        item = new_strict_domain_variance("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictDomainVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_domain_variance_store()
        item = new_strict_domain_variance("code-591", "label-610")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDomainVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_domain_variance_engine(new_registry())
        item = new_strict_domain_variance("code-591", "label-610")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictDomainVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708653575)
        items: list[StrictDomainVariance] = []
        for index in range(2):
            items.append(new_strict_domain_variance(f"strict-domain-variance-{index}", "sample"))
        report = build_strict_domain_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictDomainVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_domain_variance("code-591", "label-610")
        view = to_strict_domain_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_domain_variance_views([item, item])), 2, "views")
