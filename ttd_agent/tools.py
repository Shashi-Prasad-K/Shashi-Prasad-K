"""The agent's tools, and the guard rails around them.

Three rules are enforced here in code, not left to the model:

* **Order of steps.** Login -> pilgrim details -> hold -> pay -> ticket. A tool
  called out of order returns an error the model can read and recover from.
* **Personal data stays local.** Mobile number, OTP and ID numbers are typed by
  the pilgrim into this program (`UserIO`), never into the chat, and the model
  only ever sees masked IDs.
* **A person approves every payment.** `start_payment` shows the amount and asks
  for an explicit "yes" before any order is created; the pilgrim then pays on the
  gateway's page, and the booking is confirmed only after the gateway's signature
  checks out.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Protocol

from .payments import MockGateway, Order, PaymentError
from .portal import ID_TYPES, Pilgrim, Portal, PortalError
from .ticket import write_ticket_pdf


class UserIO(Protocol):
    def ask(self, prompt: str, secret: bool = False) -> str: ...
    def show(self, text: str) -> None: ...


class ConsoleIO:
    def ask(self, prompt: str, secret: bool = False) -> str:
        if secret:
            import getpass
            return getpass.getpass(prompt + " ")
        return input(prompt + " ").strip()

    def show(self, text: str) -> None:
        print(text)


@dataclass
class BookingSession:
    user_token: str | None = None
    pilgrims: list[Pilgrim] = field(default_factory=list)
    booking_id: str | None = None
    order: Order | None = None


class ToolError(Exception):
    pass


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOL_SPECS = [
    {"name": "list_services",
     "description": "List bookable services (darshan types and sevas) with price per person, "
                    "max pilgrims per booking and how many days ahead booking opens.",
     "input_schema": _obj({}, [])},
    {"name": "check_availability",
     "description": "Remaining tickets per time slot for a service on a date.",
     "input_schema": _obj({"service_code": {"type": "string"},
                           "date": {"type": "string", "description": "YYYY-MM-DD"}},
                          ["service_code", "date"])},
    {"name": "login",
     "description": "Log the pilgrim in. The program asks them for their mobile number and the "
                    "OTP directly; never ask for these in chat. Returns whether login succeeded.",
     "input_schema": _obj({}, [])},
    {"name": "collect_pilgrim_details",
     "description": "Ask the pilgrim, outside the chat, for name, age, gender and photo ID of each "
                    "person travelling. Returns the list with ID numbers masked. Requires login.",
     "input_schema": _obj({"count": {"type": "integer", "description": "Number of pilgrims"}},
                          ["count"])},
    {"name": "hold_slot",
     "description": "Reserve tickets for the collected pilgrims in one slot. The hold lasts a "
                    "limited time; free services are confirmed immediately. Requires pilgrim details.",
     "input_schema": _obj({"service_code": {"type": "string"},
                           "date": {"type": "string", "description": "YYYY-MM-DD"},
                           "slot_time": {"type": "string", "description": "HH:MM as listed"}},
                          ["service_code", "date", "slot_time"])},
    {"name": "start_payment",
     "description": "Ask the pilgrim to approve the amount, then open the payment gateway's "
                    "checkout for the held booking and confirm the booking once payment is "
                    "verified. The pilgrim can decline.",
     "input_schema": _obj({"booking_id": {"type": "string"}}, ["booking_id"])},
    {"name": "get_booking",
     "description": "Current status of a booking.",
     "input_schema": _obj({"booking_id": {"type": "string"}}, ["booking_id"])},
    {"name": "download_ticket",
     "description": "Save the PDF ticket of a confirmed booking and return the file path.",
     "input_schema": _obj({"booking_id": {"type": "string"}}, ["booking_id"])},
]
for _spec in TOOL_SPECS:
    _spec["strict"] = True


class BookingTools:
    def __init__(self, portal: Portal, gateway: MockGateway, io: UserIO,
                 ticket_dir: Path = Path("tickets"),
                 checkout: Callable[[Order, UserIO], dict] | None = None):
        self.portal, self.gateway, self.io = portal, gateway, io
        self.ticket_dir = ticket_dir
        self.session = BookingSession()
        self._checkout = checkout or self._mock_checkout

    # --- dispatch --------------------------------------------------------
    def run(self, name: str, args: dict) -> tuple[str, bool]:
        """Run a tool; returns (json text, is_error)."""
        fn = getattr(self, f"tool_{name}", None)
        if fn is None:
            return json.dumps({"error": f"unknown tool {name}"}), True
        try:
            return json.dumps(fn(**args), default=str), False
        except (ToolError, PortalError, PaymentError, ValueError, TypeError) as e:
            return json.dumps({"error": str(e)}), True

    @staticmethod
    def _date(text: str) -> date:
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ToolError("date must be YYYY-MM-DD") from None

    def _service(self, code: str):
        for s in self.portal.list_services():
            if s.code == code:
                return s
        raise ToolError(f"Unknown service {code!r}")

    def _own_booking(self, booking_id: str):
        b = self.portal.get_booking(booking_id)
        if b.user_token != self.session.user_token:
            raise ToolError("That booking does not belong to this session")
        return b

    # --- tools -----------------------------------------------------------
    def tool_list_services(self):
        return [{"code": s.code, "name": s.name, "price_per_person": s.price_per_person,
                 "max_pilgrims": s.max_pilgrims, "books_days_ahead": s.advance_days}
                for s in self.portal.list_services()]

    def tool_check_availability(self, service_code, date):
        slots = self.portal.availability(service_code, self._date(date))
        return {"service_code": service_code, "date": date, "remaining_by_slot": slots}

    def tool_login(self):
        if self.session.user_token:
            return {"logged_in": True, "note": "already logged in"}
        for _ in range(3):
            mobile = self.io.ask("Mobile number registered for booking (10 digits):")
            try:
                req = self.portal.send_otp(mobile)
                break
            except PortalError as e:
                self.io.show(f"  {e}")
        else:
            raise ToolError("Login cancelled: no valid mobile number")
        for _ in range(3):
            otp = self.io.ask("OTP sent by SMS:", secret=True)
            try:
                self.session.user_token = self.portal.verify_otp(req, otp)
                return {"logged_in": True}
            except PortalError as e:
                self.io.show(f"  {e}")
                req = self.portal.send_otp(mobile)
                self.io.show("  A new OTP has been sent.")
        raise ToolError("Login failed: OTP not verified")

    def tool_collect_pilgrim_details(self, count):
        if not self.session.user_token:
            raise ToolError("Log in first")
        if not 1 <= count <= 10:
            raise ToolError("count must be between 1 and 10")
        self.io.show(f"Enter details for {count} pilgrim(s). These stay on this device.")
        pilgrims = []
        for i in range(1, count + 1):
            name = self._ask_valid(f"Pilgrim {i} full name (as on ID):", lambda v: len(v) >= 2)
            age = int(self._ask_valid(f"Pilgrim {i} age:", lambda v: v.isdigit() and 0 < int(v) < 120))
            gender = self._ask_valid(f"Pilgrim {i} gender (M/F/O):", lambda v: v in ("M", "F", "O"),
                                     upper=True)
            id_type = self._ask_valid(f"Pilgrim {i} photo ID type {'/'.join(ID_TYPES)}:",
                                      lambda v: v in ID_TYPES, upper=True)
            check = (lambda v: v.isdigit() and len(v) == 12) if id_type == "AADHAAR" else (lambda v: len(v) >= 6)
            id_number = self._ask_valid(f"Pilgrim {i} {id_type} number:", check, secret=True)
            pilgrims.append(Pilgrim(name, age, gender, id_type, id_number.replace(" ", "")))
        self.session.pilgrims = pilgrims
        return {"pilgrims": [{"name": p.name, "age": p.age, "gender": p.gender, "id": p.masked_id()}
                             for p in pilgrims]}

    def _ask_valid(self, prompt, ok, secret=False, upper=False):
        for _ in range(3):
            v = self.io.ask(prompt, secret=secret).strip()
            v = v.upper() if upper else v
            if secret:
                v = v.replace(" ", "")
            if ok(v):
                return v
            self.io.show("  That doesn't look right, please try again.")
        raise ToolError(f"Pilgrim details incomplete ({prompt.rstrip(':')})")

    def tool_hold_slot(self, service_code, date, slot_time):
        if not self.session.user_token:
            raise ToolError("Log in first")
        if not self.session.pilgrims:
            raise ToolError("Collect pilgrim details first")
        b = self.portal.hold(self.session.user_token, service_code, self._date(date), slot_time,
                             self.session.pilgrims)
        self.session.booking_id, self.session.order = b.booking_id, None
        return {"booking_id": b.booking_id, "status": b.status, "amount": b.amount,
                "hold_expires_at": b.hold_expires_at.isoformat(timespec="minutes"),
                "payment_required": b.amount > 0}

    def tool_start_payment(self, booking_id):
        b = self._own_booking(booking_id)
        if b.status == "CONFIRMED":
            return {"status": "CONFIRMED", "note": "already paid"}
        if b.status != "HELD":
            raise ToolError(f"Booking is {b.status}; hold a slot again")
        svc = self._service(b.service_code)
        self.io.show(f"\nPay Rs {b.amount} for {len(b.pilgrims)} x {svc.name} on "
                     f"{b.darshan_date:%d %b %Y} at {b.slot_time} (booking {b.booking_id})?")
        if self.io.ask("Type 'yes' to continue to payment:").lower() != "yes":
            return {"status": "HELD", "payment": "declined by pilgrim"}

        order = self.session.order
        if order is None or order.booking_id != b.booking_id or order.status == "FAILED":
            order = self.gateway.create_order(b.booking_id, b.amount)
            self.session.order = order
        result = self._checkout(order, self.io)
        if "error" in result:
            return {"status": "HELD", "payment": "failed", "reason": result["error"],
                    "hold_expires_at": b.hold_expires_at.isoformat(timespec="minutes")}
        paid = self.gateway.verify(result["order_id"], result["payment_id"], result["signature"])
        b = self.portal.confirm(b.booking_id, paid.payment_id)
        return {"status": b.status, "ticket_number": b.ticket_number, "payment_ref": paid.payment_id}

    def _mock_checkout(self, order: Order, io: UserIO) -> dict:
        io.show(f"Open the secure checkout to pay: {order.checkout_url}")
        io.show("(Mock gateway: no real money moves.)")
        ok = io.ask("Did the payment succeed? (y/n):").lower().startswith("y")
        return self.gateway.simulate_checkout(order.order_id, success=ok)

    def tool_get_booking(self, booking_id):
        b = self._own_booking(booking_id)
        return {"booking_id": b.booking_id, "status": b.status, "service_code": b.service_code,
                "date": b.darshan_date.isoformat(), "slot_time": b.slot_time,
                "pilgrims": len(b.pilgrims), "amount": b.amount, "ticket_number": b.ticket_number}

    def tool_download_ticket(self, booking_id):
        b = self._own_booking(booking_id)
        if b.status != "CONFIRMED":
            raise ToolError(f"Booking is {b.status}; only confirmed bookings have a ticket")
        path = write_ticket_pdf(b, self._service(b.service_code), self.ticket_dir)
        return {"ticket_pdf": str(path.resolve())}
