"""Seasonal tag policy templates: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.strict_certification_batch.pending_certification_assignment import (
    PendingCertificationAssignment,
    normalize_pending_certification_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalTagPolicyTemplateStatus(StrEnum):
    """Where a seasonal tag policy template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalTagPolicyTemplate:
    """A seasonal tag policy template as the tag policy team keeps it."""

    code: str
    title: str
    reviewer: str
    owner_id: str
    expires_at: int
    minimum: float
    checksum: str
    status: SeasonalTagPolicyTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTagPolicyTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalTagPolicyTemplateStatus) -> bool:
        match self.status:
            case SeasonalTagPolicyTemplateStatus.PROPOSED:
                return next_ == SeasonalTagPolicyTemplateStatus.REJECTED or next_ == SeasonalTagPolicyTemplateStatus.WITHDRAWN
            case SeasonalTagPolicyTemplateStatus.APPROVED:
                match next_:
                    case SeasonalTagPolicyTemplateStatus.REJECTED | SeasonalTagPolicyTemplateStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalTagPolicyTemplateStatus.REJECTED:
                match next_:
                    case SeasonalTagPolicyTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalTagPolicyTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal tag policy template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.minimum * float(self.expires_at), 2)

    def copy(self) -> SeasonalTagPolicyTemplate:
        return SeasonalTagPolicyTemplate(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            minimum=self.minimum,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_tag_policy_template(code: str, title: str) -> SeasonalTagPolicyTemplate:
    """Starts a seasonal tag policy template in status proposed."""
    return SeasonalTagPolicyTemplate(
        code=code,
        title=title,
        reviewer="",
        owner_id="",
        expires_at=0,
        minimum=0.0,
        checksum="",
        status=SeasonalTagPolicyTemplateStatus.PROPOSED,
    )


class SeasonalTagPolicyTemplateRule(Protocol):
    """A rule a seasonal tag policy template must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTagPolicyTemplate) -> list[str]: ...


@dataclass
class SeasonalTagPolicyTemplateAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: SeasonalTagPolicyTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is out of range"]
        return []


@dataclass
class SeasonalTagPolicyTemplateRequiredReviewerRule:
    message: str

    def check(self, item: SeasonalTagPolicyTemplate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTagPolicyTemplateRequiredOwnerIdRule:
    message: str

    def check(self, item: SeasonalTagPolicyTemplate) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTagPolicyTemplateValidator:
    """Runs every rule of a seasonal tag policy template."""

    rules: list[SeasonalTagPolicyTemplateRule]

    def validate(self, item: SeasonalTagPolicyTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalTagPolicyTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTagPolicyTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_tag_policy_template_validator() -> SeasonalTagPolicyTemplateValidator:
    return SeasonalTagPolicyTemplateValidator(
        rules=[SeasonalTagPolicyTemplateAllowedReviewerRule(allowed=[]), SeasonalTagPolicyTemplateRequiredReviewerRule(message="seasonal tag policy template needs this field"), SeasonalTagPolicyTemplateRequiredOwnerIdRule(message="seasonal tag policy template needs a value")],
    )


class SeasonalTagPolicyTemplateStore(Protocol):
    """Keeps seasonal tag policy templates by code."""

    def find(self, code: str) -> SeasonalTagPolicyTemplate | None: ...

    def save(self, item: SeasonalTagPolicyTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTagPolicyTemplate]: ...


@dataclass
class MemorySeasonalTagPolicyTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTagPolicyTemplate]
    order: list[str]

    def find(self, code: str) -> SeasonalTagPolicyTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTagPolicyTemplate) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[SeasonalTagPolicyTemplate]:
        out: list[SeasonalTagPolicyTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_tag_policy_template_store() -> SeasonalTagPolicyTemplateStore:
    return MemorySeasonalTagPolicyTemplateStore(items={}, order=[])


@dataclass
class CachedSeasonalTagPolicyTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTagPolicyTemplateStore
    entries: dict[str, SeasonalTagPolicyTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTagPolicyTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTagPolicyTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTagPolicyTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTagPolicyTemplate]:
        return self.inner.list()


def new_cached_seasonal_tag_policy_template_store(
    inner: MemorySeasonalTagPolicyTemplateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTagPolicyTemplateStore:
    return CachedSeasonalTagPolicyTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTagPolicyTemplateQuery:
    """Selects seasonal tag policy templates. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTagPolicyTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTagPolicyTemplate]) -> list[SeasonalTagPolicyTemplate]:
        matched: list[SeasonalTagPolicyTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_tag_policy_templates(
    store: SeasonalTagPolicyTemplateStore,
    query: SeasonalTagPolicyTemplateQuery,
) -> list[SeasonalTagPolicyTemplate]:
    return query.apply(store.list())


class SeasonalTagPolicyTemplateStep(Protocol):
    """One step of the seasonal tag policy template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTagPolicyTemplate, value: float) -> float: ...


@dataclass
class SeasonalTagPolicyTemplateExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: SeasonalTagPolicyTemplate, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedSeasonalTagPolicyTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalTagPolicyTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalTagPolicyTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalTagPolicyTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalTagPolicyTemplateEngine:
    """Runs the seasonal tag policy template steps in order and keeps a trace of each."""

    steps: list[SeasonalTagPolicyTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalTagPolicyTemplate) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalTagPolicyTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_tag_policy_template_engine(flags: Registry) -> SeasonalTagPolicyTemplateEngine:
    return SeasonalTagPolicyTemplateEngine(
        steps=[SeasonalTagPolicyTemplateExpiresAtOffsetAdjuster(weight=1.75), FlaggedSeasonalTagPolicyTemplateAdjuster(flags=flags, flag="seasonal-tag-policy-template-manual", percent=4.1), PercentSeasonalTagPolicyTemplateAdjuster(percent=12.8)],
        trace=[],
        floor=4.5,
        ceiling=44874.6,
    )


@dataclass
class SeasonalTagPolicyTemplateView:
    """How screens and exports show a seasonal tag policy template."""

    code: str
    title: str
    reviewer: str
    owner_id: str
    expires_at_text: str
    minimum: str
    checksum: str
    status_label: str


def to_seasonal_tag_policy_template_view(item: SeasonalTagPolicyTemplate) -> SeasonalTagPolicyTemplateView:
    return SeasonalTagPolicyTemplateView(
        code=item.code,
        title=truncate(item.title, 80),
        reviewer=truncate(item.reviewer, 120),
        owner_id=item.owner_id,
        expires_at_text=str(item.expires_at),
        minimum=format(item.minimum, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_tag_policy_template_views(
    items: list[SeasonalTagPolicyTemplate],
) -> list[SeasonalTagPolicyTemplateView]:
    views: list[SeasonalTagPolicyTemplateView] = []
    for item in items:
        views.append(to_seasonal_tag_policy_template_view(item))
    return views


def sum_seasonal_tag_policy_template_view(view: SeasonalTagPolicyTemplateView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_expires_at) + parsed_minimum


def seasonal_tag_policy_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def seasonal_tag_policy_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69416.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69416.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_tag_policy_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_pending_certification_assignments_for_template(
    items: list[PendingCertificationAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_seasonal_tag_policy_templates_from_assignment(
    items: list[PendingCertificationAssignment],
) -> list[SeasonalTagPolicyTemplate]:
    out: list[SeasonalTagPolicyTemplate] = []
    for item in items:
        derived = new_seasonal_tag_policy_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_seasonal_tag_policy_template(item: SeasonalTagPolicyTemplate) -> str:
    return normalize_pending_certification_assignment_code(item.code)
