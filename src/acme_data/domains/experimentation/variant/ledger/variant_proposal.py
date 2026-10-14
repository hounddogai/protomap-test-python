"""Variant proposals: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class VariantProposalStatus(StrEnum):
    """Where a variant proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class VariantProposal:
    """One variant proposal, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    bytes_scanned: int
    unit: str
    external_ref: str
    reviewer: str
    discount: float
    status: VariantProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: VariantProposalStatus) -> bool:
        match self.status:
            case VariantProposalStatus.NEW:
                match next_:
                    case VariantProposalStatus.QUEUED | VariantProposalStatus.FAILED:
                        return True
                return False
            case VariantProposalStatus.QUEUED:
                match next_:
                    case VariantProposalStatus.DONE:
                        return True
                return False
            case VariantProposalStatus.RUNNING:
                match next_:
                    case VariantProposalStatus.FAILED:
                        return True
                return False
            case VariantProposalStatus.DONE:
                match next_:
                    case VariantProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.margin - self.discount, 2)

    def copy(self) -> VariantProposal:
        return VariantProposal(
            code=self.code,
            label=self.label,
            margin=self.margin,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_variant_proposal(code: str, label: str) -> VariantProposal:
    """Starts a variant proposal in status new."""
    return VariantProposal(
        code=code,
        label=label,
        margin=0.0,
        bytes_scanned=0,
        unit="",
        external_ref="",
        reviewer="",
        discount=0.0,
        status=VariantProposalStatus.NEW,
    )


class VariantProposalRule(Protocol):
    """A rule a variant proposal must pass. Check returns its problems, or none."""

    def check(self, item: VariantProposal) -> list[str]: ...


@dataclass
class VariantProposalDiscountRangeRule:
    min: float
    max: float

    def check(self, item: VariantProposal) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantProposalRequiredLabelRule:
    message: str

    def check(self, item: VariantProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantProposalAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: VariantProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is below minimum"]
        return []


@dataclass
class VariantProposalRequiredCodeRule:
    message: str

    def check(self, item: VariantProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantProposalBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: VariantProposal) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class VariantProposalValidator:
    """Runs every rule of a variant proposal."""

    rules: list[VariantProposalRule]

    def validate(self, item: VariantProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_proposal_validator() -> VariantProposalValidator:
    return VariantProposalValidator(
        rules=[VariantProposalDiscountRangeRule(min=1.4, max=2417.0), VariantProposalRequiredLabelRule(message="variant proposal needs an entry"), VariantProposalAllowedExternalRefRule(allowed=["rolling", "default", "pending"]), VariantProposalRequiredCodeRule(message="variant proposal needs an entry"), VariantProposalBytesScannedRangeRule(min=80, max=1000)],
    )


class VariantProposalStore(Protocol):
    """Keeps variant proposals by code."""

    def find(self, code: str) -> VariantProposal | None: ...

    def save(self, item: VariantProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantProposal]: ...


@dataclass
class MemoryVariantProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantProposal]
    order: list[str]

    def find(self, code: str) -> VariantProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantProposal) -> None:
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

    def list(self) -> list[VariantProposal]:
        out: list[VariantProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_proposal_store() -> VariantProposalStore:
    return MemoryVariantProposalStore(items={}, order=[])


@dataclass
class CachedVariantProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantProposalStore
    entries: dict[str, VariantProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantProposal]:
        return self.inner.list()


def new_cached_variant_proposal_store(
    inner: MemoryVariantProposalStore,
    ttl: int,
    clock: Clock,
) -> VariantProposalStore:
    return CachedVariantProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantProposalQuery:
    """Selects variant proposals. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantProposal) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantProposal]) -> list[VariantProposal]:
        matched: list[VariantProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_proposals(store: VariantProposalStore, query: VariantProposalQuery) -> list[VariantProposal]:
    return query.apply(store.list())


class VariantProposalAdjuster(Protocol):
    """One step of the variant proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantProposal, value: float) -> float: ...


@dataclass
class MinimumVariantProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class VariantProposalBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: VariantProposal, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class UnitVariantProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: VariantProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingVariantProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredVariantProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedVariantProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantProposalEngine:
    """Runs the variant proposal steps in order and keeps a trace of each."""

    steps: list[VariantProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantProposal) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[VariantProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_proposal_engine(flags: Registry) -> VariantProposalEngine:
    return VariantProposalEngine(
        steps=[MinimumVariantProposalAdjuster(minimum=14.3), VariantProposalBytesScannedOffsetAdjuster(weight=1.43), UnitVariantProposalAdjuster(factors={"online": 1.18, "retail": 1.24, "north": 1.14}), RoundingVariantProposalAdjuster(step=0.25), TieredVariantProposalAdjuster(bounds=[274.0, 1608.0, 3563.0], rates=[0.89, 1.12, 0.92]), FlaggedVariantProposalAdjuster(flags=flags, flag="variant-proposal-lenient", percent=-4.6)],
        trace=[],
        floor=1.2,
        ceiling=38336.0,
    )


@dataclass
class VariantProposalView:
    """How screens and exports show a variant proposal."""

    code_text: str
    label: str
    margin_text: str
    bytes_scanned: str
    unit_text: str
    external_ref: str
    reviewer: str
    discount_text: str
    status_label: str


def to_variant_proposal_view(item: VariantProposal) -> VariantProposalView:
    return VariantProposalView(
        code_text=truncate(item.code, 120),
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        unit_text=item.unit,
        external_ref=item.external_ref,
        reviewer=item.reviewer,
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_proposal_views(items: list[VariantProposal]) -> list[VariantProposalView]:
    views: list[VariantProposalView] = []
    for item in items:
        views.append(to_variant_proposal_view(item))
    return views


def sum_variant_proposal_view(view: VariantProposalView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_discount = float(view.discount_text)
    return parsed_margin + float(parsed_bytes_scanned) + parsed_discount


def variant_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18005.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18005.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_variant_proposal_code(code: str) -> str:
    """Puts a variant proposal code in its canonical VP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VP-"):
        return clean
    return f"VP-{clean.replace(' ', '-')}"
