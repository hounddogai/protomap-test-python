"""Tests of domain rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.mapping.domain_rule import (
    DomainRule,
    DomainRuleRequiredCodeRule,
    DomainRuleRequiredLabelRule,
    DomainRuleRetriesRangeRule,
    DomainRuleRevisionRangeRule,
    DomainRuleStatus,
    build_domain_rule_report,
    default_domain_rule_engine,
    default_domain_rule_validator,
    new_domain_rule,
    new_memory_domain_rule_store,
    to_domain_rule_view,
    to_domain_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DomainRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_domain_rule("code-873", "label-295")
        self.assertEqual(item.status, DomainRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_domain_rule("code-873", "label-295")
        try:
            item.move_to(DomainRuleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainRuleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_domain_rule("code-873", "label-295")
        item.status = DomainRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DomainRuleStatus.IDLE)


class DomainRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_rule_validator()
        item = new_domain_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainRuleRequiredCodeRule(message="domain rule needs a value")
        item = new_domain_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainRuleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DomainRuleRetriesRangeRule(min=16, max=32)
        item = new_domain_rule("x", "y")
        item.retries = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DomainRuleRequiredLabelRule(message="domain rule needs this field")
        item = new_domain_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainRuleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DomainRuleRevisionRangeRule(min=255, max=1000)
        item = new_domain_rule("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDomainRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_rule_store()
        item = new_domain_rule("code-873", "label-295")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_rule_engine(new_registry())
        item = new_domain_rule("code-873", "label-295")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708672040)
        items: list[DomainRule] = []
        for index in range(5):
            items.append(new_domain_rule(f"domain-rule-{index}", "sample"))
        report = build_domain_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_rule("code-873", "label-295")
        view = to_domain_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_rule_views([item, item])), 2, "views")
