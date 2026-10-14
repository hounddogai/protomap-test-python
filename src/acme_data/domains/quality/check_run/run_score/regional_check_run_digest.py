"""Regional check run digests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalCheckRunDigestStatus(StrEnum):
    """Where a regional check run digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalCheckRunDigest:
    """A regional check run digest. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    created_at: int
    currency: str
    notes: str
    batch_size: int
    attributes: dict[str, str]
    locale: str
    model_id: str
    status: RegionalCheckRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCheckRunDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCheckRunDigestStatus) -> bool:
        match self.status:
            case RegionalCheckRunDigestStatus.REQUESTED:
                match next_:
                    case RegionalCheckRunDigestStatus.GRANTED:
                        return True
                return False
            case RegionalCheckRunDigestStatus.GRANTED:
                match next_:
                    case RegionalCheckRunDigestStatus.REVOKED | RegionalCheckRunDigestStatus.EXPIRED:
                        return True
                return False
            case RegionalCheckRunDigestStatus.REVOKED:
                match next_:
                    case RegionalCheckRunDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCheckRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional check run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'regional check run digest'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.created_at) * float(self.batch_size), 2)

    def copy(self) -> RegionalCheckRunDigest:
        return RegionalCheckRunDigest(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            created_at=self.created_at,
            currency=self.currency,
            notes=self.notes,
            batch_size=self.batch_size,
            attributes=self.attributes,
            locale=self.locale,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_check_run_digest(code: str, title: str) -> RegionalCheckRunDigest:
    """Starts a regional check run digest in status requested."""
    return RegionalCheckRunDigest(
        code=code,
        title=title,
        contact_email="",
        created_at=0,
        currency="",
        notes="",
        batch_size=0,
        attributes={},
        locale="",
        model_id="",
        status=RegionalCheckRunDigestStatus.REQUESTED,
    )


class RegionalCheckRunDigestRule(Protocol):
    """A rule a regional check run digest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCheckRunDigest) -> list[str]: ...


@dataclass
class RegionalCheckRunDigestRequiredContactEmailRule:
    message: str

    def check(self, item: RegionalCheckRunDigest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunDigestCurrencyLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunDigest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunDigestCodeLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalCheckRunDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class RegionalCheckRunDigestTitleLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunDigestRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalCheckRunDigest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunDigestValidator:
    """Runs every rule of a regional check run digest."""

    rules: list[RegionalCheckRunDigestRule]

    def validate(self, item: RegionalCheckRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCheckRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCheckRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_check_run_digest_validator() -> RegionalCheckRunDigestValidator:
    return RegionalCheckRunDigestValidator(
        rules=[RegionalCheckRunDigestRequiredContactEmailRule(message="regional check run digest needs an entry"), RegionalCheckRunDigestCurrencyLengthRule(max_length=120), RegionalCheckRunDigestCodeLengthRule(max_length=86400), RegionalCheckRunDigestAllowedCodeRule(allowed=["fallback"]), RegionalCheckRunDigestTitleLengthRule(max_length=16), RegionalCheckRunDigestRequiredCurrencyRule(message="regional check run digest needs this field")],
    )


class RegionalCheckRunDigestStore(Protocol):
    """Keeps regional check run digests by code."""

    def find(self, code: str) -> RegionalCheckRunDigest | None: ...

    def save(self, item: RegionalCheckRunDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCheckRunDigest]: ...


@dataclass
class MemoryRegionalCheckRunDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCheckRunDigest]
    order: list[str]

    def find(self, code: str) -> RegionalCheckRunDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCheckRunDigest) -> None:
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

    def list(self) -> list[RegionalCheckRunDigest]:
        out: list[RegionalCheckRunDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_check_run_digest_store() -> RegionalCheckRunDigestStore:
    return MemoryRegionalCheckRunDigestStore(items={}, order=[])


@dataclass
class CachedRegionalCheckRunDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCheckRunDigestStore
    entries: dict[str, RegionalCheckRunDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCheckRunDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCheckRunDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCheckRunDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCheckRunDigest]:
        return self.inner.list()


def new_cached_regional_check_run_digest_store(
    inner: MemoryRegionalCheckRunDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalCheckRunDigestStore:
    return CachedRegionalCheckRunDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCheckRunDigestQuery:
    """Selects regional check run digests. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCheckRunDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCheckRunDigest]) -> list[RegionalCheckRunDigest]:
        matched: list[RegionalCheckRunDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_check_run_digests(
    store: RegionalCheckRunDigestStore,
    query: RegionalCheckRunDigestQuery,
) -> list[RegionalCheckRunDigest]:
    return query.apply(store.list())


class RegionalCheckRunDigestFactor(Protocol):
    """One step of the regional check run digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCheckRunDigest, value: float) -> float: ...


@dataclass
class RoundingRegionalCheckRunDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCheckRunDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalCheckRunDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCheckRunDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalCheckRunDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCheckRunDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRegionalCheckRunDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalCheckRunDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalCheckRunDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCheckRunDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalCheckRunDigestEngine:
    """Runs the regional check run digest steps in order and keeps a trace of each."""

    steps: list[RegionalCheckRunDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalCheckRunDigest) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[RegionalCheckRunDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_check_run_digest_engine() -> RegionalCheckRunDigestEngine:
    return RegionalCheckRunDigestEngine(
        steps=[RoundingRegionalCheckRunDigestAdjuster(step=1.0), TieredRegionalCheckRunDigestAdjuster(bounds=[978.0, 2027.0, 7891.0, 7922.0], rates=[1.04, 0.99, 0.96, 0.89]), PercentRegionalCheckRunDigestAdjuster(percent=-24.9), LocaleRegionalCheckRunDigestAdjuster(factors={"online": 0.78, "south": 1.38, "central": 1.37}), CapRegionalCheckRunDigestAdjuster(cap=12757.0)],
        trace=[],
        floor=4.7,
        ceiling=34179.0,
    )


@dataclass
class RegionalCheckRunDigestView:
    """How screens and exports show a regional check run digest."""

    code: str
    title: str
    contact_email: str
    created_at: str
    currency: str
    notes: str
    batch_size: str
    locale: str
    model_id: str
    status_label: str


def to_regional_check_run_digest_view(item: RegionalCheckRunDigest) -> RegionalCheckRunDigestView:
    return RegionalCheckRunDigestView(
        code=item.code,
        title=truncate(item.title, 80),
        contact_email=truncate(item.contact_email, 64),
        created_at=str(item.created_at),
        currency=truncate(item.currency, 40),
        notes=truncate(item.notes, 80),
        batch_size=str(item.batch_size),
        locale=truncate(item.locale, 40),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_check_run_digest_views(items: list[RegionalCheckRunDigest]) -> list[RegionalCheckRunDigestView]:
    views: list[RegionalCheckRunDigestView] = []
    for item in items:
        views.append(to_regional_check_run_digest_view(item))
    return views


def sum_regional_check_run_digest_view(view: RegionalCheckRunDigestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_created_at) + float(parsed_batch_size)


@dataclass
class RegionalCheckRunDigestReport:
    """Totals of regional check run digests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_regional_check_run_digest_report(
    title: str,
    items: list[RegionalCheckRunDigest],
    clock: Clock,
) -> RegionalCheckRunDigestReport:
    groups: dict[str, list[RegionalCheckRunDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCheckRunDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return RegionalCheckRunDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCheckRunDigestWorkflow:
    """Moves regional check run digests through their life cycle and keeps a journal of what it did."""

    store: RegionalCheckRunDigestStore
    validator: RegionalCheckRunDigestValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCheckRunDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional check run digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCheckRunDigestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional check run digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCheckRunDigestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional check run digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_regional_check_run_digest_workflow(
    store: RegionalCheckRunDigestStore,
    clock: Clock,
) -> RegionalCheckRunDigestWorkflow:
    return RegionalCheckRunDigestWorkflow(
        store=store,
        validator=default_regional_check_run_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_check_run_digest_engine(),
    )


def classify_regional_check_run_digest(score: float) -> str:
    """Names the band a regional check run digest score falls in."""
    if score < 58.3:
        return "critical"
    if score < 78.6:
        return "low"
    return "ok"


def regional_check_run_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
