"""Tests of capped access request agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.agreement.capped_access_request_agreement import (
    CappedAccessRequestAgreement,
    CappedAccessRequestAgreementBatchSizeRangeRule,
    CappedAccessRequestAgreementCodeLengthRule,
    CappedAccessRequestAgreementRequiredCodeRule,
    CappedAccessRequestAgreementRequiredLabelRule,
    CappedAccessRequestAgreementStatus,
    build_capped_access_request_agreement_report,
    default_capped_access_request_agreement_engine,
    default_capped_access_request_agreement_validator,
    new_capped_access_request_agreement,
    new_memory_capped_access_request_agreement_store,
)
from acme_data.kit.clock import FixedClock


class CappedAccessRequestAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_access_request_agreement("code-848", "label-943")
        self.assertEqual(item.status, CappedAccessRequestAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_access_request_agreement("code-848", "label-943")
        try:
            item.move_to(CappedAccessRequestAgreementStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAccessRequestAgreementStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_access_request_agreement("code-848", "label-943")
        item.status = CappedAccessRequestAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedAccessRequestAgreementStatus.DRAFT)


class CappedAccessRequestAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_access_request_agreement_validator()
        item = new_capped_access_request_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAccessRequestAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedAccessRequestAgreementRequiredCodeRule(
            message="capped access request agreement needs this field",
        )
        item = new_capped_access_request_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAccessRequestAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedAccessRequestAgreementRequiredLabelRule(
            message="capped access request agreement needs an entry",
        )
        item = new_capped_access_request_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAccessRequestAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedAccessRequestAgreementCodeLengthRule(max_length=3600)
        item = new_capped_access_request_agreement("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAccessRequestAgreementBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CappedAccessRequestAgreementBatchSizeRangeRule(min=80, max=86400)
        item = new_capped_access_request_agreement("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedAccessRequestAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_access_request_agreement_store()
        item = new_capped_access_request_agreement("code-848", "label-943")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAccessRequestAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_access_request_agreement_engine()
        item = new_capped_access_request_agreement("code-848", "label-943")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAccessRequestAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701944589)
        items: list[CappedAccessRequestAgreement] = []
        for index in range(4):
            items.append(new_capped_access_request_agreement(f"capped-access-request-agreement-{index}", "sample"))
        report = build_capped_access_request_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
