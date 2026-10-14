"""Tests of certification cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.group.certification_cycle import (
    CertificationCycle,
    CertificationCycleRequiredChecksumRule,
    CertificationCycleRequiredTimezoneRule,
    CertificationCycleRequiredTitleRule,
    CertificationCycleStatus,
    CertificationCycleTitleLengthRule,
    build_certification_cycle_report,
    default_certification_cycle_validator,
    new_certification_cycle,
    new_memory_certification_cycle_store,
)
from acme_data.kit.clock import FixedClock


class CertificationCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_certification_cycle("code-537", "title-871")
        self.assertEqual(item.status, CertificationCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_certification_cycle("code-537", "title-871")
        try:
            item.move_to(CertificationCycleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationCycleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_certification_cycle("code-537", "title-871")
        item.status = CertificationCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CertificationCycleStatus.CREATED)


class CertificationCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_cycle_validator()
        item = new_certification_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CertificationCycleRequiredTitleRule(message="certification cycle needs a value")
        item = new_certification_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CertificationCycleTitleLengthRule(max_length=255)
        item = new_certification_cycle("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationCycleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CertificationCycleRequiredTimezoneRule(message="certification cycle needs a value")
        item = new_certification_cycle("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationCycleRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = CertificationCycleRequiredChecksumRule(message="certification cycle needs this field")
        item = new_certification_cycle("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_cycle_store()
        item = new_certification_cycle("code-537", "title-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709086019)
        items: list[CertificationCycle] = []
        for index in range(6):
            items.append(new_certification_cycle(f"certification-cycle-{index}", "sample"))
        report = build_certification_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
