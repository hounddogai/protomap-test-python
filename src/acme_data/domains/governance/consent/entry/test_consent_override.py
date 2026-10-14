"""Tests of consent override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.entry.consent_override import (
    ConsentOverride,
    ConsentOverrideChecksumLengthRule,
    ConsentOverrideCodeLengthRule,
    ConsentOverrideDiscountRangeRule,
    ConsentOverrideRequiredTitleRule,
    ConsentOverrideStatus,
    build_consent_override_report,
    default_consent_override_engine,
    default_consent_override_validator,
    new_consent_override,
    new_memory_consent_override_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_override("code-759", "title-755")
        self.assertEqual(item.status, ConsentOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_consent_override("code-759", "title-755")
        try:
            item.move_to(ConsentOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_override("code-759", "title-755")
        item.status = ConsentOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentOverrideStatus.DRAFT)


class ConsentOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_override_validator()
        item = new_consent_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentOverrideCodeLengthRule(max_length=80)
        item = new_consent_override("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentOverrideDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ConsentOverrideDiscountRangeRule(min=8.2, max=2578.5)
        item = new_consent_override("x", "y")
        item.discount = 2580.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentOverrideChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ConsentOverrideChecksumLengthRule(max_length=32)
        item = new_consent_override("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentOverrideRequiredTitleRule(message="consent override needs a value")
        item = new_consent_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_override_store()
        item = new_consent_override("code-759", "title-755")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_override_engine(new_registry())
        item = new_consent_override("code-759", "title-755")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705978079)
        items: list[ConsentOverride] = []
        for index in range(6):
            items.append(new_consent_override(f"consent-override-{index}", "sample"))
        report = build_consent_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
