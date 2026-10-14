"""Global topic proposals: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalTopicProposalStatus(StrEnum):
    """Where a global topic proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalTopicProposal:
    """The record of a global topic proposal and its current status."""

    code: str
    title: str
    job_id: str
    pinned: bool
    watermark: int
    amount: float
    notes: str
    channel: str
    country: str
    status: GlobalTopicProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTopicProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalTopicProposalStatus) -> bool:
        match self.status:
            case GlobalTopicProposalStatus.PROPOSED:
                match next_:
                    case GlobalTopicProposalStatus.REJECTED | GlobalTopicProposalStatus.WITHDRAWN:
                        return True
                return False
            case GlobalTopicProposalStatus.APPROVED:
                return next_ == GlobalTopicProposalStatus.REJECTED
            case GlobalTopicProposalStatus.REJECTED:
                match next_:
                    case GlobalTopicProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTopicProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global topic proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global topic proposal'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.amount * float(self.watermark), 2)

    def copy(self) -> GlobalTopicProposal:
        return GlobalTopicProposal(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            pinned=self.pinned,
            watermark=self.watermark,
            amount=self.amount,
            notes=self.notes,
            channel=self.channel,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_topic_proposal(code: str, title: str) -> GlobalTopicProposal:
    """Starts a global topic proposal in status proposed."""
    return GlobalTopicProposal(
        code=code,
        title=title,
        job_id="",
        pinned=False,
        watermark=0,
        amount=0.0,
        notes="",
        channel="",
        country="",
        status=GlobalTopicProposalStatus.PROPOSED,
    )


class GlobalTopicProposalRule(Protocol):
    """A rule a global topic proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTopicProposal) -> list[str]: ...


@dataclass
class GlobalTopicProposalRequiredNotesRule:
    message: str

    def check(self, item: GlobalTopicProposal) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicProposalAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: GlobalTopicProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is missing"]
        return []


@dataclass
class GlobalTopicProposalCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTopicProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTopicProposalRequiredCodeRule:
    message: str

    def check(self, item: GlobalTopicProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicProposalAmountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalTopicProposal) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class GlobalTopicProposalValidator:
    """Runs every rule of a global topic proposal."""

    rules: list[GlobalTopicProposalRule]

    def validate(self, item: GlobalTopicProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTopicProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTopicProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_topic_proposal_validator() -> GlobalTopicProposalValidator:
    return GlobalTopicProposalValidator(
        rules=[GlobalTopicProposalRequiredNotesRule(message="global topic proposal needs an entry"), GlobalTopicProposalAllowedJobIdRule(allowed=["weighted", "tiered", "scheduled"]), GlobalTopicProposalCodePrefixRule(prefix="X"), GlobalTopicProposalRequiredCodeRule(message="global topic proposal needs a value"), GlobalTopicProposalAmountRangeRule(min=5.1, max=4453.5)],
    )


class GlobalTopicProposalStore(Protocol):
    """Keeps global topic proposals by code."""

    def find(self, code: str) -> GlobalTopicProposal | None: ...

    def save(self, item: GlobalTopicProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTopicProposal]: ...


@dataclass
class MemoryGlobalTopicProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTopicProposal]
    order: list[str]

    def find(self, code: str) -> GlobalTopicProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTopicProposal) -> None:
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

    def list(self) -> list[GlobalTopicProposal]:
        out: list[GlobalTopicProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_topic_proposal_store() -> GlobalTopicProposalStore:
    return MemoryGlobalTopicProposalStore(items={}, order=[])


@dataclass
class CachedGlobalTopicProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTopicProposalStore
    entries: dict[str, GlobalTopicProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTopicProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTopicProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTopicProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTopicProposal]:
        return self.inner.list()


def new_cached_global_topic_proposal_store(
    inner: MemoryGlobalTopicProposalStore,
    ttl: int,
    clock: Clock,
) -> GlobalTopicProposalStore:
    return CachedGlobalTopicProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTopicProposalQuery:
    """Selects global topic proposals. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTopicProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTopicProposal]) -> list[GlobalTopicProposal]:
        matched: list[GlobalTopicProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_topic_proposals(
    store: GlobalTopicProposalStore,
    query: GlobalTopicProposalQuery,
) -> list[GlobalTopicProposal]:
    return query.apply(store.list())


class GlobalTopicProposalFactor(Protocol):
    """One step of the global topic proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTopicProposal, value: float) -> float: ...


@dataclass
class PercentGlobalTopicProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTopicProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalTopicProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalTopicProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalTopicProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalTopicProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalTopicProposalEngine:
    """Runs the global topic proposal steps in order and keeps a trace of each."""

    steps: list[GlobalTopicProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalTopicProposal) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalTopicProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_topic_proposal_engine(flags: Registry) -> GlobalTopicProposalEngine:
    return GlobalTopicProposalEngine(
        steps=[PercentGlobalTopicProposalAdjuster(percent=8.8), TieredGlobalTopicProposalAdjuster(bounds=[1394.0, 8416.0], rates=[0.83, 0.86]), FlaggedGlobalTopicProposalAdjuster(flags=flags, flag="global-topic-proposal-rolling", percent=-1.2)],
        trace=[],
        floor=4.6,
        ceiling=53387.5,
    )


@dataclass
class GlobalTopicProposalView:
    """How screens and exports show a global topic proposal."""

    code_text: str
    title: str
    job_id: str
    pinned: str
    watermark: str
    amount: str
    notes: str
    channel: str
    country: str
    status_label: str


def to_global_topic_proposal_view(item: GlobalTopicProposal) -> GlobalTopicProposalView:
    return GlobalTopicProposalView(
        code_text=item.code,
        title=truncate(item.title, 64),
        job_id=item.job_id,
        pinned=f"{item.pinned}",
        watermark=str(item.watermark),
        amount=format(item.amount, ".2f"),
        notes=item.notes,
        channel=item.channel,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_global_topic_proposal_views(items: list[GlobalTopicProposal]) -> list[GlobalTopicProposalView]:
    views: list[GlobalTopicProposalView] = []
    for item in items:
        views.append(to_global_topic_proposal_view(item))
    return views


def sum_global_topic_proposal_view(view: GlobalTopicProposalView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_amount = float(view.amount)
    return float(parsed_watermark) + parsed_amount


@dataclass
class GlobalTopicProposalCoordinator:
    """Moves global topic proposals through their life cycle and keeps a journal of what it did."""

    store: GlobalTopicProposalStore
    validator: GlobalTopicProposalValidator
    clock: Clock
    journal: list[str]
    engine: GlobalTopicProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTopicProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTopicProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic proposal {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_global_topic_proposal_coordinator(
    store: GlobalTopicProposalStore,
    clock: Clock,
    flags: Registry,
) -> GlobalTopicProposalCoordinator:
    return GlobalTopicProposalCoordinator(
        store=store,
        validator=default_global_topic_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_global_topic_proposal_engine(flags),
    )


def probe_global_topic_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-topic-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_topic_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_topic_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def global_topic_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
