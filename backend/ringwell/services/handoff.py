"""Saves a request for a person to call someone back."""

from enum import StrEnum

from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert

from ringwell.db.models import CallbackRequest
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.customers import clean_name, normalize_phone
from ringwell.services.errors import InvalidName, InvalidPhone

MAX_SUMMARY_LENGTH = 1000


class HandoffReason(StrEnum):
    """Why a person is needed. Kept as a fixed list so that handoffs can be counted."""

    CALLER_ASKED = "caller_asked"
    BUSINESS_RULE = "business_rule"
    NOT_VERIFIED = "not_verified"
    CHANGE_TOO_LATE = "change_too_late"
    NO_ANSWER = "no_answer"
    EMERGENCY = "emergency"


async def request_callback(
    context: BusinessContext,
    call: CallState,
    *,
    reason: HandoffReason,
    summary: str,
    name: str | None = None,
    phone: str | None = None,
) -> None:
    """Save one request for this call, or update it if there already is one.

    The name and phone number only say whom to call. They do not verify the caller. In an
    emergency they are optional, and a bad one is dropped instead of refused.
    """
    try:
        name = clean_name(name or "")
    except InvalidName:
        if reason != HandoffReason.EMERGENCY:
            raise
        name = None
    try:
        phone = normalize_phone(phone or "", context.config.business.phone_region)
    except InvalidPhone:
        if reason != HandoffReason.EMERGENCY:
            raise
        phone = None

    request = insert(CallbackRequest).values(
        business_id=context.business_id,
        call_id=call.call_id,
        reason=reason.value,
        summary=summary.strip()[:MAX_SUMMARY_LENGTH],
        name=name,
        phone=phone,
    )
    new = request.excluded
    await context.session.execute(
        request.on_conflict_do_update(
            index_elements=["business_id", "call_id"],
            set_={
                # An emergency is never replaced by a smaller problem.
                "reason": case(
                    (
                        CallbackRequest.reason == HandoffReason.EMERGENCY.value,
                        CallbackRequest.reason,
                    ),
                    else_=new.reason,
                ),
                "summary": new.summary,
                # Details given earlier are kept if they are missing this time.
                "name": case((new.name.is_(None), CallbackRequest.name), else_=new.name),
                "phone": case((new.phone.is_(None), CallbackRequest.phone), else_=new.phone),
            },
        )
    )
