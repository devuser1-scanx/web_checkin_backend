from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.models.attendance_session import AttendanceSessionWebCheckin
from app.models.attendance_event import AttendanceEventWebCheckin


def resolve_timezone(client_timezone: Optional[str]) -> str:
    """
    Return a valid IANA timezone name for display purposes.

    The timezone only controls how a time is shown. The check-in/out instant
    itself is always taken from the server clock in UTC, so a wrong or
    spoofed value cannot change the recorded time.
    """
    if client_timezone:
        name = client_timezone.strip()

        if name and len(name) <= 100:
            try:
                ZoneInfo(name)
                return name
            except Exception:
                pass

    return settings.DEFAULT_TIMEZONE


def get_active_attendance_session(db: Session, user_id: int):
    return db.query(AttendanceSessionWebCheckin).filter(
        AttendanceSessionWebCheckin.user_id == user_id,
        AttendanceSessionWebCheckin.status == "open",
        AttendanceSessionWebCheckin.check_out_at_utc.is_(None),
    ).first()


def get_attendance_status(db: Session, user_id: int):
    active_session = get_active_attendance_session(db, user_id)

    if active_session:
        return {
            "is_checked_in": True,
            "active_session_id": active_session.id,
            "check_in_at_utc": active_session.check_in_at_utc,
            "display_timezone": active_session.display_timezone,
        }

    return {
        "is_checked_in": False,
        "active_session_id": None,
        "check_in_at_utc": None,
        "display_timezone": settings.DEFAULT_TIMEZONE,
    }


def check_in(
    db: Session,
    user_id: int,
    ip_address: str = None,
    user_agent: str = None,
    client_timezone: Optional[str] = None,
):
    active_session = get_active_attendance_session(db, user_id)

    if active_session:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is already checked in",
        )

    now_utc = datetime.now(timezone.utc)
    display_tz = resolve_timezone(client_timezone)

    session = AttendanceSessionWebCheckin(
        user_id=user_id,
        check_in_at_utc=now_utc,
        display_timezone=display_tz,
        status="open",
        check_in_source="web",
        check_in_ip=ip_address,
        check_in_user_agent=user_agent,
    )

    db.add(session)
    db.commit()
    db.refresh(session)

    event = AttendanceEventWebCheckin(
        user_id=user_id,
        attendance_session_id=session.id,
        event_type="check_in",
        event_time_utc=now_utc,
        display_timezone=display_tz,
        source="web",
        ip_address=ip_address,
        user_agent=user_agent,
    )

    db.add(event)
    db.commit()

    return session


def check_out(
    db: Session,
    user_id: int,
    ip_address: str = None,
    user_agent: str = None,
    client_timezone: Optional[str] = None,
):
    active_session = get_active_attendance_session(db, user_id)

    if not active_session:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is not currently checked in",
        )

    now_utc = datetime.now(timezone.utc)

    total_minutes = int(
        (now_utc - active_session.check_in_at_utc).total_seconds() // 60
    )

    active_session.check_out_at_utc = now_utc
    active_session.total_minutes = total_minutes
    active_session.status = "closed"
    active_session.check_out_source = "web"
    active_session.check_out_ip = ip_address
    active_session.check_out_user_agent = user_agent

    db.commit()
    db.refresh(active_session)

    event = AttendanceEventWebCheckin(
        user_id=user_id,
        attendance_session_id=active_session.id,
        event_type="check_out",
        event_time_utc=now_utc,
        # The session keeps the check-in timezone; the event records where
        # the staff member actually was when checking out.
        display_timezone=resolve_timezone(client_timezone),
        source="web",
        ip_address=ip_address,
        user_agent=user_agent,
    )

    db.add(event)
    db.commit()

    return active_session