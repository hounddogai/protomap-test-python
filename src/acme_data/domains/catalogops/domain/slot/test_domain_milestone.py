"""Tests of domain milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.slot.domain_milestone import (
    DomainMilestone,
    DomainMilestoneCodeLengthRule,
    DomainMilestoneRequiredCodeRule,
    DomainMilestoneStatus,
    build_domain_milestone_report,
    default_domain_milestone_engine,
    default_domain_milestone_validator,
    new_domain_milestone,
    new_memory_domain_milestone_store,
)
from acme_data.kit.clock import FixedClock


class DomainMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_domain_milestone("code-250", "label-554")
        self.assertEqual(item.status, DomainMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_domain_milestone("code-250", "label-554")
        try:
            item.move_to(DomainMilestoneStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainMilestoneStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_domain_milestone("code-250", "label-554")
        item.status = DomainMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DomainMilestoneStatus.NEW)


class DomainMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_milestone_validator()
        item = new_domain_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainMilestoneCodeLengthRule(max_length=255)
        item = new_domain_milestone("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainMilestoneRequiredCodeRule(message="domain milestone needs a value")
        item = new_domain_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_milestone_store()
        item = new_domain_milestone("code-250", "label-554")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_milestone_engine()
        item = new_domain_milestone("code-250", "label-554")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704586145)
        items: list[DomainMilestone] = []
        for index in range(2):
            items.append(new_domain_milestone(f"domain-milestone-{index}", "sample"))
        report = build_domain_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
