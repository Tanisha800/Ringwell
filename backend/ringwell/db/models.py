"""Database tables.

Every table except businesses has a business_id. Foreign keys between those tables
include it, so a row can never point to another business's data.
"""

import uuid
from datetime import datetime, time
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, ExcludeConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # Predictable names let later migrations refer to a constraint.
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )
    type_annotation_map: ClassVar = {
        str: Text,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
    }


class HasId:
    """A time-ordered random ID, created by PostgreSQL."""

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=func.uuidv7(), sort_order=-2
    )


class BelongsToBusiness:
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id"), sort_order=-1)


class Business(HasId, Base):
    __tablename__ = "businesses"

    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    timezone: Mapped[str]
    # The whole validated config file. FAQs, holidays and policies are read from here.
    config: Mapped[dict[str, Any]]
    # Identifies the exact config version, so a call can record which one it used.
    config_hash: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Service(HasId, BelongsToBusiness, Base):
    __tablename__ = "services"
    __table_args__ = (
        UniqueConstraint("business_id", "key"),
        # Lets other tables refer to the business and service together.
        UniqueConstraint("business_id", "id"),
        CheckConstraint("duration_minutes > 0", name="duration_positive"),
        CheckConstraint("buffer_minutes >= 0", name="buffer_not_negative"),
        CheckConstraint(
            "(price_type IN ('fixed', 'from') AND price_amount IS NOT NULL AND price_amount > 0)"
            " OR (price_type IN ('free', 'on_request') AND price_amount IS NULL)",
            name="price_amount_matches_type",
        ),
    )

    key: Mapped[str]
    name: Mapped[str]
    duration_minutes: Mapped[int]
    buffer_minutes: Mapped[int]
    price_type: Mapped[str]
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class Resource(HasId, BelongsToBusiness, Base):
    __tablename__ = "resources"
    __table_args__ = (
        UniqueConstraint("business_id", "key"),
        UniqueConstraint("business_id", "id"),
        CheckConstraint("capacity > 0", name="capacity_positive"),
    )

    key: Mapped[str]
    name: Mapped[str]
    type: Mapped[str]
    capacity: Mapped[int]
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class ResourceService(BelongsToBusiness, Base):
    """Says that a resource offers a service."""

    __tablename__ = "resource_services"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "resource_id"], ["resources.business_id", "resources.id"]
        ),
        ForeignKeyConstraint(
            ["business_id", "service_id"], ["services.business_id", "services.id"]
        ),
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    service_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)


class WorkingHours(HasId, BelongsToBusiness, Base):
    """One opening period, in the business's local time.

    Rows without a resource_id are the business's own hours. A resource with no rows
    follows those hours.
    """

    __tablename__ = "working_hours"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "resource_id"], ["resources.business_id", "resources.id"]
        ),
        UniqueConstraint(
            "business_id", "resource_id", "weekday", "opens", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_valid"),
        CheckConstraint("opens < closes", name="opens_before_closes"),
    )

    resource_id: Mapped[uuid.UUID | None]
    # 0 is Monday, the same as Python's date.weekday().
    weekday: Mapped[int] = mapped_column(SmallInteger)
    opens: Mapped[time]
    closes: Mapped[time]


class Customer(HasId, BelongsToBusiness, Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("business_id", "phone"),
        UniqueConstraint("business_id", "id"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        CheckConstraint(r"phone ~ '^\+[1-9][0-9]{6,14}$'", name="phone_is_e164"),
    )

    name: Mapped[str]
    # E.164 format, such as +15555550123.
    phone: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Booking(HasId, BelongsToBusiness, Base):
    """One resource held for one customer. Cancelled bookings stay as a record."""

    __tablename__ = "bookings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "customer_id"], ["customers.business_id", "customers.id"]
        ),
        ForeignKeyConstraint(
            ["business_id", "service_id"], ["services.business_id", "services.id"]
        ),
        ForeignKeyConstraint(
            ["business_id", "resource_id"], ["resources.business_id", "resources.id"]
        ),
        UniqueConstraint("business_id", "idempotency_key"),
        UniqueConstraint("business_id", "id"),
        CheckConstraint("status IN ('confirmed', 'cancelled')", name="status_valid"),
        # These also keep the range below from being empty. An empty range overlaps nothing,
        # so it would slip past the exclusion constraint.
        CheckConstraint("starts_at < ends_at", name="starts_before_ends"),
        CheckConstraint("ends_at <= blocked_until", name="blocked_through_the_end"),
        # Two active bookings can never hold the same resource at the same time. The end is
        # not part of the range, so one booking may start exactly when another finishes.
        ExcludeConstraint(
            (literal_column("resource_id"), "="),
            (literal_column("tstzrange(starts_at, blocked_until, '[)')"), "&&"),
            where=text("status <> 'cancelled'"),
            name="ex_bookings_no_overlap",
        ),
        Index(None, "business_id", "customer_id"),
    )

    customer_id: Mapped[uuid.UUID]
    service_id: Mapped[uuid.UUID]
    resource_id: Mapped[uuid.UUID]
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    # The end plus the service's buffer. The resource is free again from this moment.
    blocked_until: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default="confirmed")
    # Answers to the business's own booking_fields.
    extra_fields: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # The same request always sends the same key, so a retry cannot book twice.
    idempotency_key: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Call(HasId, BelongsToBusiness, Base):
    """One conversation, by text or voice."""

    __tablename__ = "calls"
    __table_args__ = (
        UniqueConstraint("business_id", "id"),
        CheckConstraint("channel IN ('text', 'voice')", name="channel_valid"),
        CheckConstraint(
            "outcome IN ('booked', 'moved', 'cancelled', 'callback', 'emergency', 'no_change')",
            name="outcome_valid",
        ),
        CheckConstraint("(ended_at IS NULL) = (outcome IS NULL)", name="ended_with_an_outcome"),
        CheckConstraint("ended_at >= started_at", name="ends_after_it_starts"),
        Index(None, "business_id", "started_at"),
    )

    channel: Mapped[str]
    started_at: Mapped[datetime]
    # Empty while the call is running, and if the server stopped before it could finish.
    ended_at: Mapped[datetime | None]
    outcome: Mapped[str | None]


class TranscriptTurn(HasId, BelongsToBusiness, Base):
    __tablename__ = "transcript_turns"
    __table_args__ = (
        ForeignKeyConstraint(["business_id", "call_id"], ["calls.business_id", "calls.id"]),
        UniqueConstraint("business_id", "call_id", "position"),
        CheckConstraint("speaker IN ('caller', 'agent')", name="speaker_valid"),
    )

    call_id: Mapped[uuid.UUID]
    # Turns and tool calls share one count, so together they show the order of events.
    position: Mapped[int]
    speaker: Mapped[str]
    text: Mapped[str]
    said_at: Mapped[datetime]


class ToolCall(HasId, BelongsToBusiness, Base):
    """What the LLM asked for and what it was told, including refusals."""

    __tablename__ = "tool_calls"
    __table_args__ = (
        ForeignKeyConstraint(["business_id", "call_id"], ["calls.business_id", "calls.id"]),
        UniqueConstraint("business_id", "call_id", "position"),
        CheckConstraint("duration_ms >= 0", name="duration_not_negative"),
    )

    call_id: Mapped[uuid.UUID]
    position: Mapped[int]
    name: Mapped[str]
    arguments: Mapped[dict[str, Any]]
    succeeded: Mapped[bool]
    result: Mapped[dict[str, Any]]
    started_at: Mapped[datetime]
    duration_ms: Mapped[int]


class PendingAction(HasId, BelongsToBusiness, Base):
    """A change that has been prepared and read back, but not yet agreed to.

    Its ID becomes the booking's idempotency key, so running it twice cannot book twice.
    """

    __tablename__ = "pending_actions"
    __table_args__ = (
        ForeignKeyConstraint(["business_id", "call_id"], ["calls.business_id", "calls.id"]),
        ForeignKeyConstraint(
            ["business_id", "booking_id"], ["bookings.business_id", "bookings.id"]
        ),
        CheckConstraint("action IN ('create', 'reschedule', 'cancel')", name="action_valid"),
        CheckConstraint(
            "used_at IS NULL OR booking_id IS NOT NULL", name="used_action_has_a_booking"
        ),
        Index(None, "business_id", "call_id"),
    )

    call_id: Mapped[uuid.UUID]
    action: Mapped[str]
    # Exactly what was read back to the caller.
    details: Mapped[dict[str, Any]]
    # How many times the caller had spoken when this was prepared.
    prepared_at_turn: Mapped[int]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    booking_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class CallbackRequest(HasId, BelongsToBusiness, Base):
    """A caller who needs a person. Staff follow up, because calls cannot be transferred."""

    __tablename__ = "callback_requests"
    __table_args__ = (
        ForeignKeyConstraint(["business_id", "call_id"], ["calls.business_id", "calls.id"]),
        # Asking again on the same call updates the request instead of adding another.
        UniqueConstraint("business_id", "call_id"),
        CheckConstraint(
            "reason IN ('caller_asked', 'business_rule', 'not_verified', 'change_too_late', "
            "'no_answer', 'emergency')",
            name="reason_valid",
        ),
        CheckConstraint("status IN ('open', 'done')", name="status_valid"),
        # Nobody should have to give their details before being told to get emergency help.
        CheckConstraint(
            "reason = 'emergency' OR (name IS NOT NULL AND phone IS NOT NULL)",
            name="someone_to_call",
        ),
        CheckConstraint(r"phone ~ '^\+[1-9][0-9]{6,14}$'", name="phone_is_e164"),
    )

    call_id: Mapped[uuid.UUID]
    reason: Mapped[str]
    summary: Mapped[str]
    name: Mapped[str | None]
    phone: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="open")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class CallPass(HasId, BelongsToBusiness, Base):
    """Permission for one voice call. Rows are deleted after about a day."""

    __tablename__ = "call_passes"
    __table_args__ = (Index(None, "issued_at"),)

    # A code made from the caller's network address, which cannot be turned back into it.
    visitor: Mapped[str]
    issued_at: Mapped[datetime]
    answered_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
