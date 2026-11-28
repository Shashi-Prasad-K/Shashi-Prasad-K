"""Render a confirmed booking as a one-page PDF ticket (no third-party dependency)."""

from __future__ import annotations

from pathlib import Path

from .portal import Booking, Service


def _esc(text: str) -> str:
    text = text.encode("latin-1", "replace").decode("latin-1")
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def ticket_lines(booking: Booking, service: Service) -> list[str]:
    lines = [
        f"Booking ID   : {booking.booking_id}",
        f"Ticket No.   : {booking.ticket_number}",
        f"Service      : {service.name}",
        f"Date / Slot  : {booking.darshan_date:%d %b %Y}  {booking.slot_time}",
        f"Amount paid  : Rs {booking.amount}   (ref {booking.payment_ref})",
        "",
        "Pilgrims:",
    ]
    for i, p in enumerate(booking.pilgrims, 1):
        lines.append(f"  {i}. {p.name}, {p.age}, {p.gender}  -  {p.masked_id()}")
    lines += [
        "",
        "Carry the original photo ID listed above for every pilgrim.",
        "SAMPLE TICKET from a mock booking - not valid for entry.",
    ]
    return lines


def write_ticket_pdf(booking: Booking, service: Service, out_dir: Path) -> Path:
    if booking.status != "CONFIRMED":
        raise ValueError("Only confirmed bookings have a ticket")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{booking.booking_id}.pdf"

    ops = ["BT", "/F1 18 Tf", "60 780 Td", "(Tirumala Darshan Ticket) Tj", "/F1 11 Tf", "0 -36 Td"]
    for line in ticket_lines(booking, service):
        ops += [f"({_esc(line)}) Tj", "0 -18 Td"]
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(bytes(out))
    return path
