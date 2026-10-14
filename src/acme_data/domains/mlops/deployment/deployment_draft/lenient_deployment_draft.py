"""Lenient deployment drafts: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.schedule.scheduled_training_run_schedule import (
    scheduled_training_run_schedule_bucket,
)
from acme_data.domains.mlops.training_run.schedule.training_run_draft import TrainingRunDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class LenientDeploymentDraftStatus(StrEnum):
    """Where a lenient deployment draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientDeploymentDraft:
    """A lenient deployment draft. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    version: int
    created_at: int
    updated_at: int
    drift: float
    region: str
    status: LenientDeploymentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeploymentDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientDeploymentDraftStatus) -> bool:
        match self.status:
            case LenientDeploymentDraftStatus.CREATED:
                return next_ == LenientDeploymentDraftStatus.VALIDATED
            case LenientDeploymentDraftStatus.VALIDATED:
                match next_:
                    case LenientDeploymentDraftStatus.PUBLISHED:
                        return True
                return False
            case LenientDeploymentDraftStatus.PUBLISHED:
                match next_:
                    case LenientDeploymentDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeploymentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient deployment draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) * float(self.updated_at), 2)

    def copy(self) -> LenientDeploymentDraft:
        return LenientDeploymentDraft(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            created_at=self.created_at,
            updated_at=self.updated_at,
            drift=self.drift,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_deployment_draft(code: str, name: str) -> LenientDeploymentDraft:
    """Starts a lenient deployment draft in status created."""
    return LenientDeploymentDraft(
        code=code,
        name=name,
        bytes_scanned=0,
        version=0,
        created_at=0,
        updated_at=0,
        drift=0.0,
        region="",
        status=LenientDeploymentDraftStatus.CREATED,
    )


class LenientDeploymentDraftRule(Protocol):
    """A rule a lenient deployment draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeploymentDraft) -> list[str]: ...


@dataclass
class LenientDeploymentDraftRequiredNameRule:
    message: str

    def check(self, item: LenientDeploymentDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentDraftCodeLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentDraftUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentDraft) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class LenientDeploymentDraftRegionLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentDraft) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentDraftBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentDraft) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeploymentDraftRequiredCodeRule:
    message: str

    def check(self, item: LenientDeploymentDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentDraftValidator:
    """Runs every rule of a lenient deployment draft."""

    rules: list[LenientDeploymentDraftRule]

    def validate(self, item: LenientDeploymentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDeploymentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeploymentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_deployment_draft_validator() -> LenientDeploymentDraftValidator:
    return LenientDeploymentDraftValidator(
        rules=[LenientDeploymentDraftRequiredNameRule(message="lenient deployment draft needs this field"), LenientDeploymentDraftCodeLengthRule(max_length=80), LenientDeploymentDraftUpdatedAtRangeRule(min=80, max=1000), LenientDeploymentDraftRegionLengthRule(max_length=255), LenientDeploymentDraftBytesScannedRangeRule(min=120, max=120), LenientDeploymentDraftRequiredCodeRule(message="lenient deployment draft needs an entry")],
    )


class LenientDeploymentDraftStore(Protocol):
    """Keeps lenient deployment drafts by code."""

    def find(self, code: str) -> LenientDeploymentDraft | None: ...

    def save(self, item: LenientDeploymentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeploymentDraft]: ...


@dataclass
class MemoryLenientDeploymentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeploymentDraft]
    order: list[str]

    def find(self, code: str) -> LenientDeploymentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeploymentDraft) -> None:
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

    def list(self) -> list[LenientDeploymentDraft]:
        out: list[LenientDeploymentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_deployment_draft_store() -> LenientDeploymentDraftStore:
    return MemoryLenientDeploymentDraftStore(items={}, order=[])


@dataclass
class CachedLenientDeploymentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeploymentDraftStore
    entries: dict[str, LenientDeploymentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeploymentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeploymentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeploymentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeploymentDraft]:
        return self.inner.list()


def new_cached_lenient_deployment_draft_store(
    inner: MemoryLenientDeploymentDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientDeploymentDraftStore:
    return CachedLenientDeploymentDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeploymentDraftQuery:
    """Selects lenient deployment drafts. Empty fields match all."""

    region: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeploymentDraft) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeploymentDraft]) -> list[LenientDeploymentDraft]:
        matched: list[LenientDeploymentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_deployment_drafts(
    store: LenientDeploymentDraftStore,
    query: LenientDeploymentDraftQuery,
) -> list[LenientDeploymentDraft]:
    return query.apply(store.list())


class LenientDeploymentDraftFactor(Protocol):
    """One step of the lenient deployment draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float: ...


@dataclass
class RegionLenientDeploymentDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientDeploymentDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientDeploymentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientDeploymentDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientDeploymentDraftBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumLenientDeploymentDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientDeploymentDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientDeploymentDraftEngine:
    """Runs the lenient deployment draft steps in order and keeps a trace of each."""

    steps: list[LenientDeploymentDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientDeploymentDraft) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDeploymentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_deployment_draft_engine(flags: Registry) -> LenientDeploymentDraftEngine:
    return LenientDeploymentDraftEngine(
        steps=[RegionLenientDeploymentDraftAdjuster(factors={"online": 1.25, "central": 0.84}), FlaggedLenientDeploymentDraftAdjuster(flags=flags, flag="lenient-deployment-draft-strict", percent=-4.7), CapLenientDeploymentDraftAdjuster(cap=26372.0), PercentLenientDeploymentDraftAdjuster(percent=-19.9), LenientDeploymentDraftBytesScannedOffsetAdjuster(weight=0.06), MinimumLenientDeploymentDraftAdjuster(minimum=18.2)],
        trace=[],
        floor=3.6,
        ceiling=87648.3,
    )


@dataclass
class LenientDeploymentDraftView:
    """How screens and exports show a lenient deployment draft."""

    code_text: str
    name_text: str
    bytes_scanned: str
    version: str
    created_at_text: str
    updated_at: str
    drift: str
    region: str
    status_label: str


def to_lenient_deployment_draft_view(item: LenientDeploymentDraft) -> LenientDeploymentDraftView:
    return LenientDeploymentDraftView(
        code_text=item.code,
        name_text=item.name,
        bytes_scanned=str(item.bytes_scanned),
        version=str(item.version),
        created_at_text=str(item.created_at),
        updated_at=str(item.updated_at),
        drift=format(item.drift, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_deployment_draft_views(items: list[LenientDeploymentDraft]) -> list[LenientDeploymentDraftView]:
    views: list[LenientDeploymentDraftView] = []
    for item in items:
        views.append(to_lenient_deployment_draft_view(item))
    return views


def sum_lenient_deployment_draft_view(view: LenientDeploymentDraftView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_version = int(view.version)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_bytes_scanned) + float(parsed_version) + float(parsed_created_at)


@dataclass
class LenientDeploymentDraftWorkflow:
    """Moves lenient deployment drafts through their life cycle and keeps a journal of what it did."""

    store: LenientDeploymentDraftStore
    validator: LenientDeploymentDraftValidator
    clock: Clock
    journal: list[str]
    engine: LenientDeploymentDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDeploymentDraftStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDeploymentDraftStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_deployment_draft_workflow(
    store: LenientDeploymentDraftStore,
    clock: Clock,
    flags: Registry,
) -> LenientDeploymentDraftWorkflow:
    return LenientDeploymentDraftWorkflow(
        store=store,
        validator=default_lenient_deployment_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_deployment_draft_engine(flags),
    )


def lenient_deployment_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21072.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21072.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_deployment_draft(score: float) -> str:
    """Names the band a lenient deployment draft score falls in."""
    if score < 46.5:
        return "elevated"
    if score < 89.3:
        return "minimal"
    return "low"


def summarize_training_run_drafts_for_draft(items: list[TrainingRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_lenient_deployment_drafts_from_draft(items: list[TrainingRunDraft]) -> list[LenientDeploymentDraft]:
    out: list[LenientDeploymentDraft] = []
    for item in items:
        derived = new_lenient_deployment_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_lenient_deployment_draft_extra(item: LenientDeploymentDraft) -> str:
    return scheduled_training_run_schedule_bucket(item.projected_value())
