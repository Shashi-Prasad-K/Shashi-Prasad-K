"""Booking portal backends.

`Portal` is the contract the agent's tools talk to. `MockPortal` is an in-memory
implementation for development, demos and tests.

There is no public TTD booking API. The official site (ttdevasthanams.ap.gov.in)
is for people, behind OTP login and CAPTCHA, and TTD actively blocks automated or
bulk booking. Do not scrape or script it. Wire a real backend in only through an
interface TTD (or an authorised partner) gives you permission to use, by writing
another class with these same methods.

The services, prices, slot capacities and rules in `MockPortal` are sample values,
not TTD's current ones: check the official site before relying on any of them.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Protocol


class PortalError(Exception):
    """A request the portal refused (bad input, no capacity, wrong state...)."""


@dataclass(frozen=True)
class Service:
    code: str
    name: str
    price_per_person: int  # rupees
    slot_times: tuple[str, ...]
    capacity_per_slot: int
    max_pilgrims: int
    advance_days: int  # how far ahead bookings open


@dataclass
class Pilgrim:
    name: str
    age: int
    gender: str  # "M" | "F" | "O"
    id_type: str  # "AADHAAR" | "PASSPORT" | "VOTER_ID" | "DRIVING_LICENCE"
    id_number: str

    def masked_id(self) -> str:
        tail = self.id_number[-4:]
        return f"{self.id_type} ****{tail}"


@dataclass
class Booking:
    booking_id: str
    user_token: str
    service_code: str
    darshan_date: date
    slot_time: str
    pilgrims: list[Pilgrim]
    amount: int
    status: str  # HELD | CONFIRMED | EXPIRED | CANCELLED
    hold_expires_at: datetime
    payment_ref: str | None = None
    ticket_number: str | None = None


class Portal(Protocol):
    def list_services(self) -> list[Service]: ...
    def availability(self, service_code: str, on: date) -> dict[str, int]: ...
    def send_otp(self, mobile: str) -> str: ...
    def verify_otp(self, request_id: str, otp: str) -> str: ...
    def hold(self, user_token: str, service_code: str, on: date, slot_time: str,
             pilgrims: list[Pilgrim]) -> Booking: ...
    def confirm(self, booking_id: str, payment_ref: str) -> Booking: ...
    def get_booking(self, booking_id: str) -> Booking: ...


SAMPLE_SERVICES = (
    Service("SED", "Special Entry Darshan (sample: Rs 300)", 300,
            tuple(f"{h:02d}:00" for h in range(7, 20)), 40, 6, 90),
    Service("SSD", "Slotted Sarva Darshan (sample: free)", 0,
            tuple(f"{h:02d}:00" for h in range(6, 22, 2)), 60, 6, 3),
    Service("ANGA", "Angapradakshinam (sample: free, 1 person)", 0,
            ("05:00",), 10, 1, 90),
)

ID_TYPES = ("AADHAAR", "PASSPORT", "VOTER_ID", "DRIVING_LICENCE")
HOLD_MINUTES = 15


class MockPortal:
    """In-memory portal. `clock` is injectable so tests can expire holds."""

    def __init__(self, services=SAMPLE_SERVICES, clock: Callable[[], datetime] = datetime.now,
                 otp_sink: Callable[[str, str], None] | None = None):
        self._services = {s.code: s for s in services}
        self._clock = clock
        self._booked: dict[tuple[str, date, str], int] = {}
        self._bookings: dict[str, Booking] = {}
        self._otps: dict[str, tuple[str, str]] = {}  # request_id -> (mobile, otp)
        self._tokens: set[str] = set()
        # Real portals SMS the OTP; the mock hands it to this callback instead.
        self._otp_sink = otp_sink or (lambda mobile, otp: print(f"[mock SMS to {mobile}] OTP {otp}"))

    # --- catalogue -------------------------------------------------------
    def list_services(self) -> list[Service]:
        return list(self._services.values())

    def _service(self, code: str) -> Service:
        try:
            return self._services[code]
        except KeyError:
            raise PortalError(f"Unknown service {code!r}") from None

    def _check_date(self, svc: Service, on: date) -> None:
        today = self._clock().date()
        if on < today:
            raise PortalError("Date is in the past")
        if on > today + timedelta(days=svc.advance_days):
            raise PortalError(f"{svc.code} bookings open only {svc.advance_days} days ahead")

    def availability(self, service_code: str, on: date) -> dict[str, int]:
        svc = self._service(service_code)
        self._check_date(svc, on)
        self._expire_holds()
        return {t: svc.capacity_per_slot - self._booked.get((svc.code, on, t), 0)
                for t in svc.slot_times}

    # --- login -----------------------------------------------------------
    def send_otp(self, mobile: str) -> str:
        if not (mobile.isdigit() and len(mobile) == 10):
            raise PortalError("Mobile number must be 10 digits")
        request_id = secrets.token_hex(8)
        otp = f"{secrets.randbelow(10**6):06d}"
        self._otps[request_id] = (mobile, otp)
        self._otp_sink(mobile, otp)
        return request_id

    def verify_otp(self, request_id: str, otp: str) -> str:
        entry = self._otps.pop(request_id, None)
        if not entry or entry[1] != otp.strip():
            raise PortalError("Wrong or expired OTP")
        token = secrets.token_hex(16)
        self._tokens.add(token)
        return token

    # --- booking ---------------------------------------------------------
    def _expire_holds(self) -> None:
        now = self._clock()
        for b in self._bookings.values():
            if b.status == "HELD" and now >= b.hold_expires_at:
                b.status = "EXPIRED"
                key = (b.service_code, b.darshan_date, b.slot_time)
                self._booked[key] -= len(b.pilgrims)

    def hold(self, user_token, service_code, on, slot_time, pilgrims):
        if user_token not in self._tokens:
            raise PortalError("Not logged in")
        svc = self._service(service_code)
        self._check_date(svc, on)
        if slot_time not in svc.slot_times:
            raise PortalError(f"{slot_time} is not a {svc.code} slot")
        if not 1 <= len(pilgrims) <= svc.max_pilgrims:
            raise PortalError(f"{svc.code} allows 1 to {svc.max_pilgrims} pilgrims per booking")
        ids = [(p.id_type, p.id_number) for p in pilgrims]
        if len(set(ids)) != len(ids):
            raise PortalError("Each pilgrim needs a different ID")
        self._expire_holds()
        key = (svc.code, on, slot_time)
        if self._booked.get(key, 0) + len(pilgrims) > svc.capacity_per_slot:
            raise PortalError("Not enough tickets left in that slot")
        self._booked[key] = self._booked.get(key, 0) + len(pilgrims)
        booking = Booking(
            booking_id="TTD" + secrets.token_hex(5).upper(),
            user_token=user_token, service_code=svc.code, darshan_date=on,
            slot_time=slot_time, pilgrims=list(pilgrims),
            amount=svc.price_per_person * len(pilgrims), status="HELD",
            hold_expires_at=self._clock() + timedelta(minutes=HOLD_MINUTES),
        )
        self._bookings[booking.booking_id] = booking
        if booking.amount == 0:  # free services confirm without payment
            self._issue(booking, "FREE")
        return booking

    def _issue(self, booking: Booking, payment_ref: str) -> None:
        booking.status = "CONFIRMED"
        booking.payment_ref = payment_ref
        booking.ticket_number = f"{booking.service_code}-{secrets.randbelow(10**10):010d}"

    def confirm(self, booking_id, payment_ref):
        booking = self.get_booking(booking_id)
        if booking.status == "CONFIRMED":
            if booking.payment_ref != payment_ref:
                raise PortalError("Booking already confirmed with a different payment")
            return booking  # idempotent
        if booking.status != "HELD":
            raise PortalError(f"Booking is {booking.status}; it can no longer be paid for")
        self._issue(booking, payment_ref)
        return booking

    def get_booking(self, booking_id):
        self._expire_holds()
        try:
            return self._bookings[booking_id]
        except KeyError:
            raise PortalError(f"No booking {booking_id}") from None
