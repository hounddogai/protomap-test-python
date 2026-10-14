"""Access request quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AccessRequestQuotaStatus(StrEnum):
    """Where a access request quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AccessRequestQuota:
    """One access request quota, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    retries: int
    maximum: float
    source: str
    column: str
    sequence: int
    timezone: str
    notes: str
    status: AccessRequestQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestQuotaStatus) -> bool:
        match self.status:
            case AccessRequestQuotaStatus.NEW:
                match next_:
                    case AccessRequestQuotaStatus.RUNNING:
                        return True
                return False
            case AccessRequestQuotaStatus.QUEUED:
                match next_:
                    case AccessRequestQuotaStatus.RUNNING | AccessRequestQuotaStatus.DONE:
                        return True
                return False
            case AccessRequestQuotaStatus.RUNNING:
                match next_:
                    case AccessRequestQuotaStatus.FAILED:
                        return True
                return False
            case AccessRequestQuotaStatus.DONE:
                return next_ == AccessRequestQuotaStatus.FAILED
        return False

    def move_to(self, next_: AccessRequestQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(float(self.sequence) + self.maximum, 2)

    def copy(self) -> AccessRequestQuota:
        return AccessRequestQuota(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            retries=self.retries,
            maximum=self.maximum,
            source=self.source,
            column=self.column,
            sequence=self.sequence,
            timezone=self.timezone,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_access_request_quota(code: str, label: str) -> AccessRequestQuota:
    """Starts a access request quota in status new."""
    return AccessRequestQuota(
        code=code,
        label=label,
        owner_id="",
        retries=0,
        maximum=0.0,
        source="",
        column="",
        sequence=0,
        timezone="",
        notes="",
        status=AccessRequestQuotaStatus.NEW,
    )


class AccessRequestQuotaRule(Protocol):
    """A rule a access request quota must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestQuota) -> list[str]: ...


@dataclass
class AccessRequestQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestQuota) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestQuotaRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestQuotaSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestQuota) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AccessRequestQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class AccessRequestQuotaSourceLengthRule:
    max_length: int

    def check(self, item: AccessRequestQuota) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestQuotaValidator:
    """Runs every rule of a access request quota."""

    rules: list[AccessRequestQuotaRule]

    def validate(self, item: AccessRequestQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_quota_validator() -> AccessRequestQuotaValidator:
    return AccessRequestQuotaValidator(
        rules=[AccessRequestQuotaRetriesRangeRule(min=32, max=3600), AccessRequestQuotaRequiredLabelRule(message="access request quota needs a value"), AccessRequestQuotaSequenceRangeRule(min=80, max=120), AccessRequestQuotaAllowedLabelRule(allowed=["scheduled"]), AccessRequestQuotaSourceLengthRule(max_length=32)],
    )


class AccessRequestQuotaStore(Protocol):
    """Keeps access request quotas by code."""

    def find(self, code: str) -> AccessRequestQuota | None: ...

    def save(self, item: AccessRequestQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestQuota]: ...


@dataclass
class MemoryAccessRequestQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestQuota]
    order: list[str]

    def find(self, code: str) -> AccessRequestQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestQuota) -> None:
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

    def list(self) -> list[AccessRequestQuota]:
        out: list[AccessRequestQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_quota_store() -> AccessRequestQuotaStore:
    return MemoryAccessRequestQuotaStore(items={}, order=[])


@dataclass
class CachedAccessRequestQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestQuotaStore
    entries: dict[str, AccessRequestQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestQuota]:
        return self.inner.list()


def new_cached_access_request_quota_store(
    inner: MemoryAccessRequestQuotaStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestQuotaStore:
    return CachedAccessRequestQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestQuotaQuery:
    """Selects access request quotas. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestQuota]) -> list[AccessRequestQuota]:
        matched: list[AccessRequestQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_quotas(
    store: AccessRequestQuotaStore,
    query: AccessRequestQuotaQuery,
) -> list[AccessRequestQuota]:
    return query.apply(store.list())


class AccessRequestQuotaFactor(Protocol):
    """One step of the access request quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestQuota, value: float) -> float: ...


@dataclass
class PercentAccessRequestQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAccessRequestQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceAccessRequestQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AccessRequestQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAccessRequestQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAccessRequestQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AccessRequestQuotaEngine:
    """Runs the access request quota steps in order and keeps a trace of each."""

    steps: list[AccessRequestQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestQuota) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[AccessRequestQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_quota_engine(flags: Registry) -> AccessRequestQuotaEngine:
    return AccessRequestQuotaEngine(
        steps=[PercentAccessRequestQuotaAdjuster(percent=-12.7), FlaggedAccessRequestQuotaAdjuster(flags=flags, flag="access-request-quota-rolling", percent=-5.8), SourceAccessRequestQuotaAdjuster(factors={"south": 1.03}), RoundingAccessRequestQuotaAdjuster(step=5.0), CapAccessRequestQuotaAdjuster(cap=13046.0)],
        trace=[],
        floor=2.5,
        ceiling=11492.7,
    )


@dataclass
class AccessRequestQuotaView:
    """How screens and exports show a access request quota."""

    code: str
    label: str
    owner_id: str
    retries: str
    maximum: str
    source: str
    column: str
    sequence_text: str
    timezone: str
    notes: str
    status_label: str


def to_access_request_quota_view(item: AccessRequestQuota) -> AccessRequestQuotaView:
    return AccessRequestQuotaView(
        code=item.code,
        label=truncate(item.label, 40),
        owner_id=item.owner_id,
        retries=str(item.retries),
        maximum=format(item.maximum, ".2f"),
        source=item.source,
        column=item.column,
        sequence_text=str(item.sequence),
        timezone=item.timezone,
        notes=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_quota_views(items: list[AccessRequestQuota]) -> list[AccessRequestQuotaView]:
    views: list[AccessRequestQuotaView] = []
    for item in items:
        views.append(to_access_request_quota_view(item))
    return views


def sum_access_request_quota_view(view: AccessRequestQuotaView) -> float:
    parsed_retries = int(view.retries)
    parsed_maximum = float(view.maximum)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_retries) + parsed_maximum + float(parsed_sequence)


@dataclass
class AccessRequestQuotaDesk:
    """Moves access request quotas through their life cycle and keeps a journal of what it did."""

    store: AccessRequestQuotaStore
    validator: AccessRequestQuotaValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_access_request_quota_desk(
    store: AccessRequestQuotaStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestQuotaDesk:
    return AccessRequestQuotaDesk(
        store=store,
        validator=default_access_request_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_quota_engine(flags),
    )


def merge_access_request_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_access_request_quota(score: float) -> str:
    """Names the band a access request quota score falls in."""
    if score < 19.6:
        return "minimal"
    if score < 49.1:
        return "low"
    if score < 87.5:
        return "high"
    return "medium"


def access_request_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46655.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46655.0:
            break
        spent += amount
        accepted += 1
    return accepted


def access_request_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
