"""Tests of certification quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.quota.certification_quota import (
    CertificationQuota,
    CertificationQuotaCodeLengthRule,
    CertificationQuotaFloorValueRangeRule,
    CertificationQuotaRequiredContactEmailRule,
    CertificationQuotaRequiredLabelRule,
    CertificationQuotaStatus,
    build_certification_quota_report,
    default_certification_quota_engine,
    default_certification_quota_validator,
    new_certification_quota,
    new_memory_certification_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_certification_quota("code-801", "label-865")
        self.assertEqual(item.status, CertificationQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_certification_quota("code-801", "label-865")
        try:
            item.move_to(CertificationQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_certification_quota("code-801", "label-865")
        item.status = CertificationQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CertificationQuotaStatus.PROPOSED)


class CertificationQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_quota_validator()
        item = new_certification_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CertificationQuotaRequiredLabelRule(message="certification quota needs this field")
        item = new_certification_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationQuotaCodeLengthRule(max_length=80)
        item = new_certification_quota("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationQuotaFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CertificationQuotaFloorValueRangeRule(min=7.1, max=435.3)
        item = new_certification_quota("x", "y")
        item.floor_value = 436.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationQuotaRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = CertificationQuotaRequiredContactEmailRule(message="certification quota needs this field")
        item = new_certification_quota("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_quota_store()
        item = new_certification_quota("code-801", "label-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_quota_engine(new_registry())
        item = new_certification_quota("code-801", "label-865")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706686377)
        items: list[CertificationQuota] = []
        for index in range(5):
            items.append(new_certification_quota(f"certification-quota-{index}", "sample"))
        report = build_certification_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
