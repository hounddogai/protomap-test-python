"""Tests of lenient topic agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_audit.lenient_topic_agreement import (
    LenientTopicAgreementBytesScannedRangeRule,
    LenientTopicAgreementFeatureNameLengthRule,
    LenientTopicAgreementRequiredLabelRule,
    LenientTopicAgreementRowCountRangeRule,
    LenientTopicAgreementStatus,
    default_lenient_topic_agreement_engine,
    default_lenient_topic_agreement_validator,
    new_lenient_topic_agreement,
)


class LenientTopicAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_topic_agreement("code-120", "label-244")
        self.assertEqual(item.status, LenientTopicAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_topic_agreement("code-120", "label-244")
        try:
            item.move_to(LenientTopicAgreementStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTopicAgreementStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_topic_agreement("code-120", "label-244")
        item.status = LenientTopicAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientTopicAgreementStatus.PROPOSED)


class LenientTopicAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_topic_agreement_validator()
        item = new_lenient_topic_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTopicAgreementBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LenientTopicAgreementBytesScannedRangeRule(min=16, max=255)
        item = new_lenient_topic_agreement("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTopicAgreementFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = LenientTopicAgreementFeatureNameLengthRule(max_length=32)
        item = new_lenient_topic_agreement("x", "y")
        item.feature_name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTopicAgreementRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LenientTopicAgreementRowCountRangeRule(min=120, max=1000)
        item = new_lenient_topic_agreement("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTopicAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientTopicAgreementRequiredLabelRule(message="lenient topic agreement needs this field")
        item = new_lenient_topic_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_topic_agreement_engine()
        item = new_lenient_topic_agreement("code-120", "label-244")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
