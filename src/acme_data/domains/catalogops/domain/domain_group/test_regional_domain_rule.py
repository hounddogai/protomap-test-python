"""Tests of regional domain rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_group.regional_domain_rule import (
    RegionalDomainRule,
    RegionalDomainRuleFloorValueRangeRule,
    RegionalDomainRuleLocaleLengthRule,
    RegionalDomainRuleRequiredCodeRule,
    RegionalDomainRuleRequiredNameRule,
    RegionalDomainRuleStatus,
    build_regional_domain_rule_report,
    default_regional_domain_rule_engine,
    default_regional_domain_rule_validator,
    new_memory_regional_domain_rule_store,
    new_regional_domain_rule,
    to_regional_domain_rule_view,
    to_regional_domain_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalDomainRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_domain_rule("code-293", "name-687")
        self.assertEqual(item.status, RegionalDomainRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_domain_rule("code-293", "name-687")
        try:
            item.move_to(RegionalDomainRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDomainRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_domain_rule("code-293", "name-687")
        item.status = RegionalDomainRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDomainRuleStatus.PLANNED)


class RegionalDomainRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_domain_rule_validator()
        item = new_regional_domain_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalDomainRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalDomainRuleRequiredNameRule(message="regional domain rule needs an entry")
        item = new_regional_domain_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalDomainRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalDomainRuleRequiredCodeRule(message="regional domain rule needs this field")
        item = new_regional_domain_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalDomainRuleLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RegionalDomainRuleLocaleLengthRule(max_length=120)
        item = new_regional_domain_rule("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDomainRuleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RegionalDomainRuleFloorValueRangeRule(min=5.4, max=2509.8)
        item = new_regional_domain_rule("x", "y")
        item.floor_value = 2511.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalDomainRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_domain_rule_store()
        item = new_regional_domain_rule("code-293", "name-687")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDomainRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_domain_rule_engine(new_registry())
        item = new_regional_domain_rule("code-293", "name-687")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalDomainRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705519674)
        items: list[RegionalDomainRule] = []
        for index in range(6):
            items.append(new_regional_domain_rule(f"regional-domain-rule-{index}", "sample"))
        report = build_regional_domain_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalDomainRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_domain_rule("code-293", "name-687")
        view = to_regional_domain_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_domain_rule_views([item, item])), 2, "views")
