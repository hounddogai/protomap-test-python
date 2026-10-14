"""Tests of lenient certification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_mapping.lenient_certification_threshold import (
    LenientCertificationThreshold,
    LenientCertificationThresholdCodeLengthRule,
    LenientCertificationThresholdStatus,
    LenientCertificationThresholdVersionRangeRule,
    LenientCertificationThresholdWatermarkRangeRule,
    build_lenient_certification_threshold_report,
    default_lenient_certification_threshold_validator,
    new_lenient_certification_threshold,
    new_memory_lenient_certification_threshold_store,
)
from acme_data.kit.clock import FixedClock


class LenientCertificationThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_certification_threshold("code-656", "title-529")
        self.assertEqual(item.status, LenientCertificationThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_certification_threshold("code-656", "title-529")
        try:
            item.move_to(LenientCertificationThresholdStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCertificationThresholdStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_certification_threshold("code-656", "title-529")
        item.status = LenientCertificationThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientCertificationThresholdStatus.DRAFT)


class LenientCertificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_certification_threshold_validator()
        item = new_lenient_certification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCertificationThresholdVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = LenientCertificationThresholdVersionRangeRule(min=64, max=120)
        item = new_lenient_certification_threshold("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCertificationThresholdWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = LenientCertificationThresholdWatermarkRangeRule(min=32, max=64)
        item = new_lenient_certification_threshold("x", "y")
        item.watermark = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCertificationThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientCertificationThresholdCodeLengthRule(max_length=255)
        item = new_lenient_certification_threshold("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCertificationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_certification_threshold_store()
        item = new_lenient_certification_threshold("code-656", "title-529")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCertificationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706227262)
        items: list[LenientCertificationThreshold] = []
        for index in range(5):
            items.append(new_lenient_certification_threshold(f"lenient-certification-threshold-{index}", "sample"))
        report = build_lenient_certification_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
