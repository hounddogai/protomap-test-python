"""Primary glossary term templates: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryGlossaryTermTemplateStatus(StrEnum):
    """Where a primary glossary term template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryGlossaryTermTemplate:
    """A primary glossary term template. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    attributes: dict[str, str]
    capacity: int
    active: bool
    title: str
    archived: bool
    freshness_hours: int
    external_ref: str
    status: PrimaryGlossaryTermTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryGlossaryTermTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryGlossaryTermTemplateStatus) -> bool:
        match self.status:
            case PrimaryGlossaryTermTemplateStatus.PROPOSED:
                return next_ == PrimaryGlossaryTermTemplateStatus.APPROVED
            case PrimaryGlossaryTermTemplateStatus.APPROVED:
                match next_:
                    case PrimaryGlossaryTermTemplateStatus.REJECTED | PrimaryGlossaryTermTemplateStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryGlossaryTermTemplateStatus.REJECTED:
                match next_:
                    case PrimaryGlossaryTermTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryGlossaryTermTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary glossary term template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.capacity) + float(self.freshness_hours), 2)

    def copy(self) -> PrimaryGlossaryTermTemplate:
        return PrimaryGlossaryTermTemplate(
            code=self.code,
            label=self.label,
            visible=self.visible,
            attributes=self.attributes,
            capacity=self.capacity,
            active=self.active,
            title=self.title,
            archived=self.archived,
            freshness_hours=self.freshness_hours,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_glossary_term_template(code: str, label: str) -> PrimaryGlossaryTermTemplate:
    """Starts a primary glossary term template in status proposed."""
    return PrimaryGlossaryTermTemplate(
        code=code,
        label=label,
        visible=False,
        attributes={},
        capacity=0,
        active=False,
        title="",
        archived=False,
        freshness_hours=0,
        external_ref="",
        status=PrimaryGlossaryTermTemplateStatus.PROPOSED,
    )


class PrimaryGlossaryTermTemplateRule(Protocol):
    """A rule a primary glossary term template must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]: ...


@dataclass
class PrimaryGlossaryTermTemplateVisibleGuardRule:
    limit: int

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        if item.visible and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryGlossaryTermTemplateRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGlossaryTermTemplateRequiredLabelRule:
    message: str

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGlossaryTermTemplateRequiredCodeRule:
    message: str

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGlossaryTermTemplateExternalRefLengthRule:
    max_length: int

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryGlossaryTermTemplateTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryGlossaryTermTemplateValidator:
    """Runs every rule of a primary glossary term template."""

    rules: list[PrimaryGlossaryTermTemplateRule]

    def validate(self, item: PrimaryGlossaryTermTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryGlossaryTermTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryGlossaryTermTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_glossary_term_template_validator() -> PrimaryGlossaryTermTemplateValidator:
    return PrimaryGlossaryTermTemplateValidator(
        rules=[PrimaryGlossaryTermTemplateVisibleGuardRule(limit=120), PrimaryGlossaryTermTemplateRequiredExternalRefRule(message="primary glossary term template needs a value"), PrimaryGlossaryTermTemplateRequiredLabelRule(message="primary glossary term template needs this field"), PrimaryGlossaryTermTemplateRequiredCodeRule(message="primary glossary term template needs an entry"), PrimaryGlossaryTermTemplateExternalRefLengthRule(max_length=32), PrimaryGlossaryTermTemplateTitleLengthRule(max_length=255)],
    )


class PrimaryGlossaryTermTemplateModifier(Protocol):
    """One step of the primary glossary term template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryGlossaryTermTemplate, value: float) -> float: ...


@dataclass
class MinimumPrimaryGlossaryTermTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryGlossaryTermTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelPrimaryGlossaryTermTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryGlossaryTermTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryGlossaryTermTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryGlossaryTermTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryGlossaryTermTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryGlossaryTermTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryGlossaryTermTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryGlossaryTermTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryGlossaryTermTemplateEngine:
    """Runs the primary glossary term template steps in order and keeps a trace of each."""

    steps: list[PrimaryGlossaryTermTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryGlossaryTermTemplate) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryGlossaryTermTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_glossary_term_template_engine(flags: Registry) -> PrimaryGlossaryTermTemplateEngine:
    return PrimaryGlossaryTermTemplateEngine(
        steps=[MinimumPrimaryGlossaryTermTemplateAdjuster(minimum=22.0), LabelPrimaryGlossaryTermTemplateAdjuster(factors={"north": 0.87, "east": 0.71, "south": 1.24}), RoundingPrimaryGlossaryTermTemplateAdjuster(step=1.0), FlaggedPrimaryGlossaryTermTemplateAdjuster(flags=flags, flag="primary-glossary-term-template-adaptive", percent=0.1), TieredPrimaryGlossaryTermTemplateAdjuster(bounds=[2824.0, 3291.0, 7037.0], rates=[0.86, 0.97, 1.02])],
        trace=[],
        floor=4.4,
        ceiling=19721.0,
    )


def primary_glossary_term_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_primary_glossary_term_template_code(code: str) -> str:
    """Puts a primary glossary term template code in its canonical PGTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PGTT-"):
        return clean
    return f"PGTT-{clean.replace(' ', '-')}"
