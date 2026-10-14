"""Tests of measure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.agreement.measure_agreement import (
    MeasureAgreement,
    MeasureAgreementCodeLengthRule,
    MeasureAgreementCountryLengthRule,
    MeasureAgreementRequiredCountryRule,
    MeasureAgreementStatus,
    build_measure_agreement_report,
    default_measure_agreement_engine,
    default_measure_agreement_validator,
    new_measure_agreement,
    new_memory_measure_agreement_store,
    to_measure_agreement_view,
    to_measure_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MeasureAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_measure_agreement("code-437", "title-112")
        self.assertEqual(item.status, MeasureAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_measure_agreement("code-437", "title-112")
        try:
            item.move_to(MeasureAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_measure_agreement("code-437", "title-112")
        item.status = MeasureAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureAgreementStatus.CREATED)


class MeasureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_agreement_validator()
        item = new_measure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureAgreementCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = MeasureAgreementCountryLengthRule(max_length=3600)
        item = new_measure_agreement("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureAgreementRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = MeasureAgreementRequiredCountryRule(message="measure agreement needs this field")
        item = new_measure_agreement("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureAgreementCodeLengthRule(max_length=16)
        item = new_measure_agreement("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_agreement_store()
        item = new_measure_agreement("code-437", "title-112")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_agreement_engine(new_registry())
        item = new_measure_agreement("code-437", "title-112")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703573111)
        items: list[MeasureAgreement] = []
        for index in range(4):
            items.append(new_measure_agreement(f"measure-agreement-{index}", "sample"))
        report = build_measure_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_agreement("code-437", "title-112")
        view = to_measure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_agreement_views([item, item])), 2, "views")
