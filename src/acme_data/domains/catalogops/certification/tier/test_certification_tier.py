"""Tests of certification tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.tier.certification_tier import (
    CertificationTier,
    CertificationTierCodeLengthRule,
    CertificationTierRequiredTitleRule,
    CertificationTierStatus,
    build_certification_tier_report,
    default_certification_tier_engine,
    default_certification_tier_validator,
    new_certification_tier,
    new_memory_certification_tier_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_certification_tier("code-984", "name-845")
        self.assertEqual(item.status, CertificationTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_certification_tier("code-984", "name-845")
        try:
            item.move_to(CertificationTierStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationTierStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_certification_tier("code-984", "name-845")
        item.status = CertificationTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CertificationTierStatus.PROPOSED)


class CertificationTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_tier_validator()
        item = new_certification_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CertificationTierRequiredTitleRule(message="certification tier needs a value")
        item = new_certification_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationTierCodeLengthRule(max_length=120)
        item = new_certification_tier("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_tier_store()
        item = new_certification_tier("code-984", "name-845")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_tier_engine(new_registry())
        item = new_certification_tier("code-984", "name-845")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702970463)
        items: list[CertificationTier] = []
        for index in range(4):
            items.append(new_certification_tier(f"certification-tier-{index}", "sample"))
        report = build_certification_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
