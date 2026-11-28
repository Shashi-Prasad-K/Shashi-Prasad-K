import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from ttd_agent.agent import BookingAgent
from ttd_agent.payments import MockGateway, PaymentError
from ttd_agent.portal import MockPortal, Pilgrim, PortalError
from ttd_agent.tools import BookingTools


class ScriptedIO:
    """Answers prompts from a queue; captures the OTP the mock portal 'sends'."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.shown = []
        self.prompts = []
        self.otp = None

    def ask(self, prompt, secret=False):
        self.prompts.append(prompt)
        a = self.answers.pop(0)
        return self.otp if a == "<OTP>" else a

    def show(self, text):
        self.shown.append(text)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 9, 0)

    def __call__(self):
        return self.now


DAY = "2026-12-10"
PILGRIM = ["Ravi Kumar", "34", "m", "aadhaar", "1234 5678 9012"]


def make(answers, clock=None):
    io = ScriptedIO(answers)
    portal = MockPortal(clock=clock or Clock(), otp_sink=lambda m, otp: setattr(io, "otp", otp))
    return BookingTools(portal, MockGateway(), io), io


def call(tools, name, **args):
    text, err = tools.run(name, args)
    return json.loads(text), err


def test_full_paid_flow_writes_ticket(tmp_path):
    tools, io = make(["9876543210", "<OTP>", *PILGRIM, "yes", "y"])
    tools.ticket_dir = tmp_path
    assert call(tools, "login") == ({"logged_in": True}, False)
    out, _ = call(tools, "collect_pilgrim_details", count=1)
    assert out["pilgrims"][0]["id"] == "AADHAAR ****9012"
    assert "1234" not in json.dumps(out)  # full ID never reaches the model
    hold, err = call(tools, "hold_slot", service_code="SED", date=DAY, slot_time="10:00")
    assert not err and hold["amount"] == 300 and hold["payment_required"]
    paid, err = call(tools, "start_payment", booking_id=hold["booking_id"])
    assert not err and paid["status"] == "CONFIRMED"
    ticket, err = call(tools, "download_ticket", booking_id=hold["booking_id"])
    pdf = open(ticket["ticket_pdf"], "rb").read()
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert b"****9012" in pdf and b"123456789012" not in pdf


def test_steps_out_of_order_are_refused():
    tools, _ = make([])
    out, err = call(tools, "hold_slot", service_code="SED", date=DAY, slot_time="10:00")
    assert err and "Log in" in out["error"]
    out, err = call(tools, "download_ticket", booking_id="TTDX")
    assert err


def test_payment_needs_explicit_yes():
    tools, io = make(["9876543210", "<OTP>", *PILGRIM, "no"])
    call(tools, "login")
    call(tools, "collect_pilgrim_details", count=1)
    hold, _ = call(tools, "hold_slot", service_code="SED", date=DAY, slot_time="10:00")
    out, _ = call(tools, "start_payment", booking_id=hold["booking_id"])
    assert out["status"] == "HELD" and "declined" in out["payment"]
    assert tools.session.order is None  # no order created without approval


def test_failed_payment_then_retry_succeeds():
    tools, _ = make(["9876543210", "<OTP>", *PILGRIM, "yes", "n", "yes", "y"])
    call(tools, "login")
    call(tools, "collect_pilgrim_details", count=1)
    hold, _ = call(tools, "hold_slot", service_code="SED", date=DAY, slot_time="10:00")
    first, _ = call(tools, "start_payment", booking_id=hold["booking_id"])
    assert first["payment"] == "failed"
    second, _ = call(tools, "start_payment", booking_id=hold["booking_id"])
    assert second["status"] == "CONFIRMED"


def test_hold_expires_and_releases_capacity():
    clock = Clock()
    tools, _ = make(["9876543210", "<OTP>", *PILGRIM, "yes"], clock)
    call(tools, "login")
    call(tools, "collect_pilgrim_details", count=1)
    hold, _ = call(tools, "hold_slot", service_code="SED", date=DAY, slot_time="10:00")
    before = call(tools, "check_availability", service_code="SED", date=DAY)[0]
    clock.now += timedelta(minutes=16)
    after = call(tools, "check_availability", service_code="SED", date=DAY)[0]
    assert after["remaining_by_slot"]["10:00"] == before["remaining_by_slot"]["10:00"] + 1
    out, err = call(tools, "start_payment", booking_id=hold["booking_id"])
    assert err and "EXPIRED" in out["error"]


def test_free_service_confirms_without_payment():
    tools, _ = make(["9876543210", "<OTP>", *PILGRIM])
    call(tools, "login")
    call(tools, "collect_pilgrim_details", count=1)
    hold, _ = call(tools, "hold_slot", service_code="SSD", date="2026-12-03", slot_time="06:00")
    assert hold["status"] == "CONFIRMED" and not hold["payment_required"]


def test_portal_rules():
    clock = Clock()
    portal = MockPortal(clock=clock, otp_sink=lambda m, o: None)
    p = Pilgrim("A", 30, "M", "AADHAAR", "111122223333")
    with pytest.raises(PortalError):
        portal.hold("bad-token", "SED", date(2026, 12, 10), "10:00", [p])
    with pytest.raises(PortalError):
        portal.availability("SED", date(2026, 11, 1))  # past
    with pytest.raises(PortalError):
        portal.availability("SSD", date(2026, 12, 30))  # beyond booking window


def test_gateway_rejects_forged_signature():
    gw = MockGateway()
    order = gw.create_order("TTD1", 300)
    with pytest.raises(PaymentError):
        gw.verify(order.order_id, "pay_fake", "0" * 64)


# --- agent loop with a fake model -------------------------------------------

def block(**kw):
    return SimpleNamespace(**kw)


class FakeClient:
    """Plays back canned model turns and records each request."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return self.turns.pop(0)


def tool_turn(name, **args):
    return block(stop_reason="tool_use",
                 content=[block(type="tool_use", id=f"tu_{name}", name=name, input=args)])


def test_agent_drives_tools_to_completion(tmp_path):
    tools, io = make(["9876543210", "<OTP>", *PILGRIM, "yes", "y"])
    tools.ticket_dir = tmp_path
    booking = {}

    class Turns(list):
        def pop(self, i=0):
            turn = super().pop(i)
            return turn(booking) if callable(turn) else turn

    turns = Turns([
        tool_turn("login"),
        tool_turn("collect_pilgrim_details", count=1),
        tool_turn("hold_slot", service_code="SED", date=DAY, slot_time="10:00"),
        lambda b: tool_turn("start_payment", booking_id=tools.session.booking_id),
        lambda b: tool_turn("download_ticket", booking_id=tools.session.booking_id),
        block(stop_reason="end_turn", content=[block(type="text", text="Booked! Ticket saved.")]),
    ])
    client = FakeClient([])
    client.turns = turns
    agent = BookingAgent(tools, client=client)
    assert agent.send("Book SED for 1 on 10 Dec at 10am") == "Booked! Ticket saved."

    assert list(tmp_path.glob("*.pdf"))
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5" and req["fallbacks"] == "default"
    assert all(t["strict"] for t in req["tools"])
    # Full tool results went back to the model, none carried the raw ID number.
    sent = json.dumps([m["content"] for m in agent.messages if m["role"] == "user"], default=str)
    assert "123456789012" not in sent and "9876543210" not in sent
