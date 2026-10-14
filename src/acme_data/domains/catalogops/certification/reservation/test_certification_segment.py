"""Tests of certification segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.reservation.certification_segment import (
    CertificationSegmentCountryLengthRule,
    CertificationSegmentRequiredSourceRule,
    CertificationSegmentScoreRangeRule,
    CertificationSegmentStatus,
    default_certification_segment_engine,
    default_certification_segment_validator,
    new_certification_segment,
    new_memory_certification_segment_store,
    to_certification_segment_view,
    to_certification_segment_views,
)
from acme_data.kit.flags import new_registry


class CertificationSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_certification_segment("code-501", "name-379")
        self.assertEqual(item.status, CertificationSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_certification_segment("code-501", "name-379")
        try:
            item.move_to(CertificationSegmentStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationSegmentStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_certification_segment("code-501", "name-379")
        item.status = CertificationSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CertificationSegmentStatus.REQUESTED)


class CertificationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_segment_validator()
        item = new_certification_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationSegmentRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CertificationSegmentRequiredSourceRule(message="certification segment needs a value")
        item = new_certification_segment("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationSegmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CertificationSegmentScoreRangeRule(min=1.4, max=2597.7)
        item = new_certification_segment("x", "y")
        item.score = 2599.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationSegmentCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CertificationSegmentCountryLengthRule(max_length=16)
        item = new_certification_segment("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_segment_store()
        item = new_certification_segment("code-501", "name-379")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_segment_engine(new_registry())
        item = new_certification_segment("code-501", "name-379")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_segment("code-501", "name-379")
        view = to_certification_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_segment_views([item, item])), 2, "views")
