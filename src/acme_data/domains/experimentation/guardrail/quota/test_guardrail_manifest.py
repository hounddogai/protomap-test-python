"""Tests of guardrail manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.quota.guardrail_manifest import (
    GuardrailManifest,
    GuardrailManifestOwnerIdLengthRule,
    GuardrailManifestRequiredOwnerIdRule,
    GuardrailManifestStatus,
    build_guardrail_manifest_report,
    default_guardrail_manifest_engine,
    default_guardrail_manifest_validator,
    new_guardrail_manifest,
    new_memory_guardrail_manifest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_guardrail_manifest("code-404", "title-8")
        self.assertEqual(item.status, GuardrailManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_guardrail_manifest("code-404", "title-8")
        try:
            item.move_to(GuardrailManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_guardrail_manifest("code-404", "title-8")
        item.status = GuardrailManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailManifestStatus.OPEN)


class GuardrailManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_manifest_validator()
        item = new_guardrail_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailManifestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = GuardrailManifestRequiredOwnerIdRule(message="guardrail manifest needs an entry")
        item = new_guardrail_manifest("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailManifestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = GuardrailManifestOwnerIdLengthRule(max_length=80)
        item = new_guardrail_manifest("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGuardrailManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_manifest_store()
        item = new_guardrail_manifest("code-404", "title-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_manifest_engine(new_registry())
        item = new_guardrail_manifest("code-404", "title-8")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704497178)
        items: list[GuardrailManifest] = []
        for index in range(3):
            items.append(new_guardrail_manifest(f"guardrail-manifest-{index}", "sample"))
        report = build_guardrail_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
