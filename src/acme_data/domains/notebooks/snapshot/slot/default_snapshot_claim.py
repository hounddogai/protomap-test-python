"""Default snapshot claims: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSnapshotClaimStatus(StrEnum):
    """Where a default snapshot claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultSnapshotClaim:
    """A default snapshot claim. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    discount: float
    rate: float
    cost: float
    retries: int
    status: DefaultSnapshotClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSnapshotClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultSnapshotClaimStatus) -> bool:
        match self.status:
            case DefaultSnapshotClaimStatus.NEW:
                return next_ == DefaultSnapshotClaimStatus.DONE or next_ == DefaultSnapshotClaimStatus.FAILED
            case DefaultSnapshotClaimStatus.QUEUED:
                match next_:
                    case DefaultSnapshotClaimStatus.FAILED:
                        return True
                return False
            case DefaultSnapshotClaimStatus.RUNNING:
                return next_ == DefaultSnapshotClaimStatus.DONE or next_ == DefaultSnapshotClaimStatus.FAILED
            case DefaultSnapshotClaimStatus.DONE:
                match next_:
                    case DefaultSnapshotClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSnapshotClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default snapshot claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.version) + float(self.retries), 2)

    def copy(self) -> DefaultSnapshotClaim:
        return DefaultSnapshotClaim(
            code=self.code,
            name=self.name,
            version=self.version,
            discount=self.discount,
            rate=self.rate,
            cost=self.cost,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_snapshot_claim(code: str, name: str) -> DefaultSnapshotClaim:
    """Starts a default snapshot claim in status new."""
    return DefaultSnapshotClaim(
        code=code,
        name=name,
        version=0,
        discount=0.0,
        rate=0.0,
        cost=0.0,
        retries=0,
        status=DefaultSnapshotClaimStatus.NEW,
    )


class DefaultSnapshotClaimRule(Protocol):
    """A rule a default snapshot claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSnapshotClaim) -> list[str]: ...


@dataclass
class DefaultSnapshotClaimCodeLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotClaimCodePrefixRule:
    prefix: str

    def check(self, item: DefaultSnapshotClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultSnapshotClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultSnapshotClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class DefaultSnapshotClaimRequiredCodeRule:
    message: str

    def check(self, item: DefaultSnapshotClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSnapshotClaimVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSnapshotClaim) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSnapshotClaimValidator:
    """Runs every rule of a default snapshot claim."""

    rules: list[DefaultSnapshotClaimRule]

    def validate(self, item: DefaultSnapshotClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSnapshotClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSnapshotClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_snapshot_claim_validator() -> DefaultSnapshotClaimValidator:
    return DefaultSnapshotClaimValidator(
        rules=[DefaultSnapshotClaimCodeLengthRule(max_length=16), DefaultSnapshotClaimCodePrefixRule(prefix="ACM"), DefaultSnapshotClaimAllowedCodeRule(allowed=["global", "seasonal"]), DefaultSnapshotClaimRequiredCodeRule(message="default snapshot claim needs an entry"), DefaultSnapshotClaimVersionRangeRule(min=64, max=80)],
    )


class DefaultSnapshotClaimFactor(Protocol):
    """One step of the default snapshot claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSnapshotClaim, value: float) -> float: ...


@dataclass
class DefaultSnapshotClaimRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: DefaultSnapshotClaim, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentDefaultSnapshotClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultSnapshotClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultSnapshotClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultSnapshotClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultSnapshotClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSnapshotClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultSnapshotClaimEngine:
    """Runs the default snapshot claim steps in order and keeps a trace of each."""

    steps: list[DefaultSnapshotClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultSnapshotClaim) -> float:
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

    def evaluate_all(self, items: list[DefaultSnapshotClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_snapshot_claim_engine() -> DefaultSnapshotClaimEngine:
    return DefaultSnapshotClaimEngine(
        steps=[DefaultSnapshotClaimRateOffsetAdjuster(weight=1.95), PercentDefaultSnapshotClaimAdjuster(percent=-1.4), TieredDefaultSnapshotClaimAdjuster(bounds=[2245.0, 5347.0, 6504.0], rates=[0.98, 1.19, 1.19]), CapDefaultSnapshotClaimAdjuster(cap=35040.0)],
        trace=[],
        floor=1.1,
        ceiling=10091.6,
    )


@dataclass
class DefaultSnapshotClaimView:
    """How screens and exports show a default snapshot claim."""

    code: str
    name_text: str
    version: str
    discount: str
    rate_text: str
    cost_text: str
    retries: str
    status_label: str


def to_default_snapshot_claim_view(item: DefaultSnapshotClaim) -> DefaultSnapshotClaimView:
    return DefaultSnapshotClaimView(
        code=truncate(item.code, 40),
        name_text=truncate(item.name, 40),
        version=str(item.version),
        discount=format(item.discount, ".2f"),
        rate_text=format(item.rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_default_snapshot_claim_views(items: list[DefaultSnapshotClaim]) -> list[DefaultSnapshotClaimView]:
    views: list[DefaultSnapshotClaimView] = []
    for item in items:
        views.append(to_default_snapshot_claim_view(item))
    return views


def sum_default_snapshot_claim_view(view: DefaultSnapshotClaimView) -> float:
    parsed_version = int(view.version)
    parsed_discount = float(view.discount)
    parsed_rate = float(view.rate_text)
    return float(parsed_version) + parsed_discount + parsed_rate


@dataclass
class DefaultSnapshotClaimReport:
    """Totals of default snapshot claims by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_snapshot_claim_report(
    title: str,
    items: list[DefaultSnapshotClaim],
    clock: Clock,
) -> DefaultSnapshotClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSnapshotClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_snapshot_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_snapshot_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-snapshot-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_snapshot_claim_code(code: str) -> str:
    """Puts a default snapshot claim code in its canonical DSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSC-"):
        return clean
    return f"DSC-{clean.replace(' ', '-')}"
