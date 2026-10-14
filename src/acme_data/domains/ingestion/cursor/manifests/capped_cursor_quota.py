"""Capped cursor quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedCursorQuotaStatus(StrEnum):
    """Where a capped cursor quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedCursorQuota:
    """One capped cursor quota, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    unit: str
    ends_at: int
    watermark: int
    contact_email: str
    status: CappedCursorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCursorQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCursorQuotaStatus) -> bool:
        match self.status:
            case CappedCursorQuotaStatus.CREATED:
                match next_:
                    case CappedCursorQuotaStatus.VALIDATED | CappedCursorQuotaStatus.RETIRED:
                        return True
                return False
            case CappedCursorQuotaStatus.VALIDATED:
                return next_ == CappedCursorQuotaStatus.PUBLISHED
            case CappedCursorQuotaStatus.PUBLISHED:
                match next_:
                    case CappedCursorQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCursorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cursor quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.ceiling * float(self.watermark), 2)

    def copy(self) -> CappedCursorQuota:
        return CappedCursorQuota(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            unit=self.unit,
            ends_at=self.ends_at,
            watermark=self.watermark,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_cursor_quota(code: str, label: str) -> CappedCursorQuota:
    """Starts a capped cursor quota in status created."""
    return CappedCursorQuota(
        code=code,
        label=label,
        ceiling=0.0,
        unit="",
        ends_at=0,
        watermark=0,
        contact_email="",
        status=CappedCursorQuotaStatus.CREATED,
    )


class CappedCursorQuotaRule(Protocol):
    """A rule a capped cursor quota must pass. Check returns its problems, or none."""

    def check(self, item: CappedCursorQuota) -> list[str]: ...


@dataclass
class CappedCursorQuotaCodeLengthRule:
    max_length: int

    def check(self, item: CappedCursorQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCursorQuotaRequiredContactEmailRule:
    message: str

    def check(self, item: CappedCursorQuota) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorQuotaCodePrefixRule:
    prefix: str

    def check(self, item: CappedCursorQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCursorQuotaRequiredLabelRule:
    message: str

    def check(self, item: CappedCursorQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorQuotaValidator:
    """Runs every rule of a capped cursor quota."""

    rules: list[CappedCursorQuotaRule]

    def validate(self, item: CappedCursorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCursorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCursorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cursor_quota_validator() -> CappedCursorQuotaValidator:
    return CappedCursorQuotaValidator(
        rules=[CappedCursorQuotaCodeLengthRule(max_length=3600), CappedCursorQuotaRequiredContactEmailRule(message="capped cursor quota needs a value"), CappedCursorQuotaCodePrefixRule(prefix="X"), CappedCursorQuotaRequiredLabelRule(message="capped cursor quota needs this field")],
    )


class CappedCursorQuotaStore(Protocol):
    """Keeps capped cursor quotas by code."""

    def find(self, code: str) -> CappedCursorQuota | None: ...

    def save(self, item: CappedCursorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCursorQuota]: ...


@dataclass
class MemoryCappedCursorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCursorQuota]
    order: list[str]

    def find(self, code: str) -> CappedCursorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCursorQuota) -> None:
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

    def list(self) -> list[CappedCursorQuota]:
        out: list[CappedCursorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cursor_quota_store() -> CappedCursorQuotaStore:
    return MemoryCappedCursorQuotaStore(items={}, order=[])


@dataclass
class CachedCappedCursorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCursorQuotaStore
    entries: dict[str, CappedCursorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCursorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCursorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCursorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCursorQuota]:
        return self.inner.list()


def new_cached_capped_cursor_quota_store(
    inner: MemoryCappedCursorQuotaStore,
    ttl: int,
    clock: Clock,
) -> CappedCursorQuotaStore:
    return CachedCappedCursorQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedCursorQuotaQuery:
    """Selects capped cursor quotas. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCursorQuota) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCursorQuota]) -> list[CappedCursorQuota]:
        matched: list[CappedCursorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cursor_quotas(
    store: CappedCursorQuotaStore,
    query: CappedCursorQuotaQuery,
) -> list[CappedCursorQuota]:
    return query.apply(store.list())


class CappedCursorQuotaAdjuster(Protocol):
    """One step of the capped cursor quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCursorQuota, value: float) -> float: ...


@dataclass
class TieredCappedCursorQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCursorQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedCursorQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCursorQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedCursorQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCursorQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedCursorQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCursorQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedCursorQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCursorQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitCappedCursorQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedCursorQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedCursorQuotaEngine:
    """Runs the capped cursor quota steps in order and keeps a trace of each."""

    steps: list[CappedCursorQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedCursorQuota) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CappedCursorQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_cursor_quota_engine(flags: Registry) -> CappedCursorQuotaEngine:
    return CappedCursorQuotaEngine(
        steps=[TieredCappedCursorQuotaAdjuster(bounds=[1055.0, 1605.0, 2948.0], rates=[1.1, 0.99, 1.14]), CapCappedCursorQuotaAdjuster(cap=32466.0), FlaggedCappedCursorQuotaAdjuster(flags=flags, flag="capped-cursor-quota-batched", percent=4.0), PercentCappedCursorQuotaAdjuster(percent=-7.3), RoundingCappedCursorQuotaAdjuster(step=1.0), UnitCappedCursorQuotaAdjuster(factors={"east": 0.78})],
        trace=[],
        floor=4.1,
        ceiling=47604.0,
    )


@dataclass
class CappedCursorQuotaView:
    """How screens and exports show a capped cursor quota."""

    code: str
    label: str
    ceiling: str
    unit: str
    ends_at_text: str
    watermark: str
    contact_email: str
    status_label: str


def to_capped_cursor_quota_view(item: CappedCursorQuota) -> CappedCursorQuotaView:
    return CappedCursorQuotaView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 64),
        ceiling=format(item.ceiling, ".2f"),
        unit=item.unit,
        ends_at_text=str(item.ends_at),
        watermark=str(item.watermark),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_capped_cursor_quota_views(items: list[CappedCursorQuota]) -> list[CappedCursorQuotaView]:
    views: list[CappedCursorQuotaView] = []
    for item in items:
        views.append(to_capped_cursor_quota_view(item))
    return views


def sum_capped_cursor_quota_view(view: CappedCursorQuotaView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_ends_at = int(view.ends_at_text)
    parsed_watermark = int(view.watermark)
    return parsed_ceiling + float(parsed_ends_at) + float(parsed_watermark)


@dataclass
class CappedCursorQuotaCoordinator:
    """Moves capped cursor quotas through their life cycle and keeps a journal of what it did."""

    store: CappedCursorQuotaStore
    validator: CappedCursorQuotaValidator
    clock: Clock
    journal: list[str]
    engine: CappedCursorQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCursorQuotaStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCursorQuotaStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_cursor_quota_coordinator(
    store: CappedCursorQuotaStore,
    clock: Clock,
    flags: Registry,
) -> CappedCursorQuotaCoordinator:
    return CappedCursorQuotaCoordinator(
        store=store,
        validator=default_capped_cursor_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_cursor_quota_engine(flags),
    )


def capped_cursor_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9411.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9411.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_cursor_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cursor-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
