"""Chat with the booking agent in a terminal: `ttd-agent` or `python -m ttd_agent`."""

from __future__ import annotations

import argparse
from pathlib import Path

from .agent import MODEL, BookingAgent
from .payments import MockGateway
from .portal import MockPortal
from .tools import BookingTools, ConsoleIO


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Tirumala darshan booking agent (mock portal)")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--tickets", type=Path, default=Path("tickets"), help="where PDFs are saved")
    args = ap.parse_args(argv)

    io = ConsoleIO()
    tools = BookingTools(MockPortal(), MockGateway(), io, ticket_dir=args.tickets)
    agent = BookingAgent(tools, model=args.model, effort=args.effort)

    print("Tirumala booking assistant (MOCK portal and payments; no real tickets or money).")
    print("Type 'quit' to exit.\n")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text.lower() in {"quit", "exit"}:
            break
        if text:
            print(f"\nagent> {agent.send(text)}\n")


if __name__ == "__main__":
    main()
