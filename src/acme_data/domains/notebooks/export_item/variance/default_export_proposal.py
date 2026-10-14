"""Default export proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultExportProposalStatus(StrEnum):
    """Where a default export proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultExportProposal:
    """A default export proposal as the export team keeps it."""

    code: str
    name: str
    channel: str
    checksum: str
    summary: str
    bytes_scanned: int
    status: DefaultExportProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportProposalStatus) -> bool:
        match self.status:
            case DefaultExportProposalStatus.REQUESTED:
                match next_:
                    case DefaultExportProposalStatus.GRANTED | DefaultExportProposalStatus.EXPIRED:
                        return True
                return False
            case DefaultExportProposalStatus.GRANTED:
                match next_:
                    case DefaultExportProposalStatus.REVOKED | DefaultExportProposalStatus.EXPIRED:
                        return True
                return False
            case DefaultExportProposalStatus.REVOKED:
                match next_:
                    case DefaultExportProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultExportProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> DefaultExportProposal:
        return DefaultExportProposal(
            code=self.code,
            name=self.name,
            channel=self.channel,
            checksum=self.checksum,
            summary=self.summary,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_export_proposal(code: str, name: str) -> DefaultExportProposal:
    """Starts a default export proposal in status requested."""
    return DefaultExportProposal(
        code=code,
        name=name,
        channel="",
        checksum="",
        summary="",
        bytes_scanned=0,
        status=DefaultExportProposalStatus.REQUESTED,
    )


class DefaultExportProposalRule(Protocol):
    """A rule a default export proposal must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportProposal) -> list[str]: ...


@dataclass
class DefaultExportProposalCodeLengthRule:
    max_length: int

    def check(self, item: DefaultExportProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportProposalRequiredNameRule:
    message: str

    def check(self, item: DefaultExportProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportProposalChannelLengthRule:
    max_length: int

    def check(self, item: DefaultExportProposal) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportProposalRequiredCodeRule:
    message: str

    def check(self, item: DefaultExportProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportProposalAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: DefaultExportProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is inconsistent"]
        return []


@dataclass
class DefaultExportProposalChecksumLengthRule:
    max_length: int

    def check(self, item: DefaultExportProposal) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportProposalValidator:
    """Runs every rule of a default export proposal."""

    rules: list[DefaultExportProposalRule]

    def validate(self, item: DefaultExportProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExportProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_proposal_validator() -> DefaultExportProposalValidator:
    return DefaultExportProposalValidator(
        rules=[DefaultExportProposalCodeLengthRule(max_length=32), DefaultExportProposalRequiredNameRule(message="default export proposal needs this field"), DefaultExportProposalChannelLengthRule(max_length=16), DefaultExportProposalRequiredCodeRule(message="default export proposal needs this field"), DefaultExportProposalAllowedSummaryRule(allowed=["seasonal", "scheduled", "tiered"]), DefaultExportProposalChecksumLengthRule(max_length=120)],
    )


class DefaultExportProposalStore(Protocol):
    """Keeps default export proposals by code."""

    def find(self, code: str) -> DefaultExportProposal | None: ...

    def save(self, item: DefaultExportProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExportProposal]: ...


@dataclass
class MemoryDefaultExportProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExportProposal]
    order: list[str]

    def find(self, code: str) -> DefaultExportProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExportProposal) -> None:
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

    def list(self) -> list[DefaultExportProposal]:
        out: list[DefaultExportProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_export_proposal_store() -> DefaultExportProposalStore:
    return MemoryDefaultExportProposalStore(items={}, order=[])


@dataclass
class CachedDefaultExportProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExportProposalStore
    entries: dict[str, DefaultExportProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExportProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExportProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExportProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExportProposal]:
        return self.inner.list()


def new_cached_default_export_proposal_store(
    inner: MemoryDefaultExportProposalStore,
    ttl: int,
    clock: Clock,
) -> DefaultExportProposalStore:
    return CachedDefaultExportProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExportProposalQuery:
    """Selects default export proposals. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExportProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExportProposal]) -> list[DefaultExportProposal]:
        matched: list[DefaultExportProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_export_proposals(
    store: DefaultExportProposalStore,
    query: DefaultExportProposalQuery,
) -> list[DefaultExportProposal]:
    return query.apply(store.list())


class DefaultExportProposalModifier(Protocol):
    """One step of the default export proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExportProposal, value: float) -> float: ...


@dataclass
class FlaggedDefaultExportProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultExportProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelDefaultExportProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DefaultExportProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultExportProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExportProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultExportProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultExportProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultExportProposalEngine:
    """Runs the default export proposal steps in order and keeps a trace of each."""

    steps: list[DefaultExportProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultExportProposal) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultExportProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_export_proposal_engine(flags: Registry) -> DefaultExportProposalEngine:
    return DefaultExportProposalEngine(
        steps=[FlaggedDefaultExportProposalAdjuster(flags=flags, flag="default-export-proposal-lenient", percent=-4.5), ChannelDefaultExportProposalAdjuster(factors={"east": 1.39, "north": 0.88}), TieredDefaultExportProposalAdjuster(bounds=[519.0, 2062.0, 5506.0], rates=[0.97, 1.19, 1.19]), CapDefaultExportProposalAdjuster(cap=16239.0)],
        trace=[],
        floor=4.7,
        ceiling=48063.9,
    )


@dataclass
class DefaultExportProposalReport:
    """Totals of default export proposals by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_default_export_proposal_report(
    title: str,
    items: list[DefaultExportProposal],
    clock: Clock,
) -> DefaultExportProposalReport:
    groups: dict[str, list[DefaultExportProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultExportProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultExportProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultExportProposalService:
    """Moves default export proposals through their life cycle and keeps a journal of what it did."""

    store: DefaultExportProposalStore
    validator: DefaultExportProposalValidator
    clock: Clock
    journal: list[str]
    engine: DefaultExportProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExportProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExportProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export proposal {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_export_proposal_service(
    store: DefaultExportProposalStore,
    clock: Clock,
    flags: Registry,
) -> DefaultExportProposalService:
    return DefaultExportProposalService(
        store=store,
        validator=default_default_export_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_default_export_proposal_engine(flags),
    )


def probe_default_export_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-export-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_export_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
