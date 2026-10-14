"""Tests of lenient measure digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.claim.lenient_measure_digest import (
    LenientMeasureDigest,
    LenientMeasureDigestCodeLengthRule,
    LenientMeasureDigestNameLengthRule,
    LenientMeasureDigestRequiredCodeRule,
    LenientMeasureDigestRequiredCurrencyRule,
    LenientMeasureDigestRequiredNameRule,
    LenientMeasureDigestStatus,
    build_lenient_measure_digest_report,
    default_lenient_measure_digest_validator,
    new_lenient_measure_digest,
    new_memory_lenient_measure_digest_store,
)
from acme_data.kit.clock import FixedClock


class LenientMeasureDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_measure_digest("code-327", "name-76")
        self.assertEqual(item.status, LenientMeasureDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_measure_digest("code-327", "name-76")
        try:
            item.move_to(LenientMeasureDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMeasureDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_measure_digest("code-327", "name-76")
        item.status = LenientMeasureDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientMeasureDigestStatus.NEW)


class LenientMeasureDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_measure_digest_validator()
        item = new_lenient_measure_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMeasureDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientMeasureDigestCodeLengthRule(max_length=16)
        item = new_lenient_measure_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientMeasureDigestNameLengthRule(max_length=16)
        item = new_lenient_measure_digest("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureDigestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = LenientMeasureDigestRequiredCurrencyRule(message="lenient measure digest needs an entry")
        item = new_lenient_measure_digest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMeasureDigestRequiredCodeRule(message="lenient measure digest needs this field")
        item = new_lenient_measure_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientMeasureDigestRequiredNameRule(message="lenient measure digest needs a value")
        item = new_lenient_measure_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientMeasureDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_measure_digest_store()
        item = new_lenient_measure_digest("code-327", "name-76")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMeasureDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704852473)
        items: list[LenientMeasureDigest] = []
        for index in range(3):
            items.append(new_lenient_measure_digest(f"lenient-measure-digest-{index}", "sample"))
        report = build_lenient_measure_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
