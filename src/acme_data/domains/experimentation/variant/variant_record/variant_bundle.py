"""Variant bundles: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class VariantBundleStatus(StrEnum):
    """Where a variant bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantBundle:
    """One variant bundle, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    revision: int
    limit: int
    watermark: int
    label: str
    phone: str
    amount: float
    contact_email: str
    rate: float
    status: VariantBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantBundleStatus) -> bool:
        match self.status:
            case VariantBundleStatus.REQUESTED:
                match next_:
                    case VariantBundleStatus.GRANTED | VariantBundleStatus.EXPIRED:
                        return True
                return False
            case VariantBundleStatus.GRANTED:
                match next_:
                    case VariantBundleStatus.REVOKED | VariantBundleStatus.EXPIRED:
                        return True
                return False
            case VariantBundleStatus.REVOKED:
                match next_:
                    case VariantBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(float(self.revision) * float(self.watermark), 2)

    def copy(self) -> VariantBundle:
        return VariantBundle(
            code=self.code,
            title=self.title,
            channel=self.channel,
            revision=self.revision,
            limit=self.limit,
            watermark=self.watermark,
            label=self.label,
            phone=self.phone,
            amount=self.amount,
            contact_email=self.contact_email,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_bundle(code: str, title: str) -> VariantBundle:
    """Starts a variant bundle in status requested."""
    return VariantBundle(
        code=code,
        title=title,
        channel="",
        revision=0,
        limit=0,
        watermark=0,
        label="",
        phone="",
        amount=0.0,
        contact_email="",
        rate=0.0,
        status=VariantBundleStatus.REQUESTED,
    )


class VariantBundleRule(Protocol):
    """A rule a variant bundle must pass. Check returns its problems, or none."""

    def check(self, item: VariantBundle) -> list[str]: ...


@dataclass
class VariantBundleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: VariantBundle) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class VariantBundleRequiredTitleRule:
    message: str

    def check(self, item: VariantBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantBundleCodeLengthRule:
    max_length: int

    def check(self, item: VariantBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantBundleRequiredChannelRule:
    message: str

    def check(self, item: VariantBundle) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantBundleValidator:
    """Runs every rule of a variant bundle."""

    rules: list[VariantBundleRule]

    def validate(self, item: VariantBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_bundle_validator() -> VariantBundleValidator:
    return VariantBundleValidator(
        rules=[VariantBundleWatermarkRangeRule(min=64, max=3600), VariantBundleRequiredTitleRule(message="variant bundle needs an entry"), VariantBundleCodeLengthRule(max_length=64), VariantBundleRequiredChannelRule(message="variant bundle needs an entry")],
    )


@dataclass
class VariantBundleView:
    """How screens and exports show a variant bundle."""

    code: str
    title_text: str
    channel: str
    revision_text: str
    limit: str
    watermark: str
    label_text: str
    phone: str
    amount: str
    contact_email: str
    rate_text: str
    status_label: str


def to_variant_bundle_view(item: VariantBundle) -> VariantBundleView:
    return VariantBundleView(
        code=item.code,
        title_text=truncate(item.title, 64),
        channel=item.channel,
        revision_text=str(item.revision),
        limit=str(item.limit),
        watermark=str(item.watermark),
        label_text=item.label,
        phone=item.phone,
        amount=format(item.amount, ".2f"),
        contact_email=item.contact_email,
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_bundle_views(items: list[VariantBundle]) -> list[VariantBundleView]:
    views: list[VariantBundleView] = []
    for item in items:
        views.append(to_variant_bundle_view(item))
    return views


def sum_variant_bundle_view(view: VariantBundleView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_limit = int(view.limit)
    parsed_watermark = int(view.watermark)
    return float(parsed_revision) + float(parsed_limit) + float(parsed_watermark)


def normalize_variant_bundle_code(code: str) -> str:
    """Puts a variant bundle code in its canonical VB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VB-"):
        return clean
    return f"VB-{clean.replace(' ', '-')}"


def variant_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def variant_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
