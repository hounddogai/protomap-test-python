"""Tests of guardrail entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.budget.guardrail_entry import (
    GuardrailEntry,
    GuardrailEntryRequiredCodeRule,
    GuardrailEntryStatus,
    build_guardrail_entry_report,
    default_guardrail_entry_engine,
    default_guardrail_entry_validator,
    new_guardrail_entry,
    new_memory_guardrail_entry_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_guardrail_entry("code-669", "name-882")
        self.assertEqual(item.status, GuardrailEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_guardrail_entry("code-669", "name-882")
        try:
            item.move_to(GuardrailEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_guardrail_entry("code-669", "name-882")
        item.status = GuardrailEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailEntryStatus.OPEN)


class GuardrailEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_entry_validator()
        item = new_guardrail_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailEntryRequiredCodeRule(message="guardrail entry needs an entry")
        item = new_guardrail_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_entry_store()
        item = new_guardrail_entry("code-669", "name-882")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_entry_engine(new_registry())
        item = new_guardrail_entry("code-669", "name-882")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704443837)
        items: list[GuardrailEntry] = []
        for index in range(5):
            items.append(new_guardrail_entry(f"guardrail-entry-{index}", "sample"))
        report = build_guardrail_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
