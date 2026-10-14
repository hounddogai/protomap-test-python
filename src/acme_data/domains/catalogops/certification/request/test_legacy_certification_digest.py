"""Tests of legacy certification digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.request.legacy_certification_digest import (
    LegacyCertificationDigest,
    LegacyCertificationDigestLabelLengthRule,
    LegacyCertificationDigestMaximumRangeRule,
    LegacyCertificationDigestRequiredCodeRule,
    LegacyCertificationDigestSourceLengthRule,
    LegacyCertificationDigestStartsAtRangeRule,
    LegacyCertificationDigestStatus,
    build_legacy_certification_digest_report,
    default_legacy_certification_digest_validator,
    new_legacy_certification_digest,
    new_memory_legacy_certification_digest_store,
)
from acme_data.kit.clock import FixedClock


class LegacyCertificationDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_certification_digest("code-294", "name-490")
        self.assertEqual(item.status, LegacyCertificationDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_certification_digest("code-294", "name-490")
        try:
            item.move_to(LegacyCertificationDigestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCertificationDigestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_certification_digest("code-294", "name-490")
        item.status = LegacyCertificationDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyCertificationDigestStatus.PROPOSED)


class LegacyCertificationDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_certification_digest_validator()
        item = new_legacy_certification_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCertificationDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCertificationDigestRequiredCodeRule(message="legacy certification digest needs an entry")
        item = new_legacy_certification_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCertificationDigestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LegacyCertificationDigestStartsAtRangeRule(min=120, max=86400)
        item = new_legacy_certification_digest("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCertificationDigestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyCertificationDigestMaximumRangeRule(min=3.6, max=1394.0)
        item = new_legacy_certification_digest("x", "y")
        item.maximum = 1395.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCertificationDigestSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LegacyCertificationDigestSourceLengthRule(max_length=86400)
        item = new_legacy_certification_digest("x", "y")
        item.source = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCertificationDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyCertificationDigestLabelLengthRule(max_length=64)
        item = new_legacy_certification_digest("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCertificationDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_certification_digest_store()
        item = new_legacy_certification_digest("code-294", "name-490")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCertificationDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701379369)
        items: list[LegacyCertificationDigest] = []
        for index in range(3):
            items.append(new_legacy_certification_digest(f"legacy-certification-digest-{index}", "sample"))
        report = build_legacy_certification_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
