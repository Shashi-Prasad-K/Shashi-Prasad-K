"""The booking agent: a Claude tool-use loop over `BookingTools`."""

from __future__ import annotations

from datetime import date

from .tools import TOOL_SPECS, BookingTools

MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """You are a booking assistant for pilgrims visiting Tirumala (Tirupati). You help \
them book darshan or seva tickets from start to finish: pick a service, date and slot, log in, \
enter pilgrim details, pay, and save the ticket.

How to work:
- Find out what they want (service, date, number of people, preferred time), then check \
availability and offer a few concrete slots. Resolve relative dates against today's date, given below.
- Call `login` and `collect_pilgrim_details` yourself when needed. The program asks the pilgrim \
for their mobile number, OTP and ID numbers directly. Never ask for those in chat, and if someone \
types one into the chat anyway, don't repeat it back.
- Before `hold_slot`, confirm service, date, slot and number of pilgrims in one short message.
- After a hold, tell them the amount and the hold expiry, then call `start_payment`. The program \
shows the amount and asks them to approve it; you never handle card or UPI details.
- If payment is declined or fails, explain that the hold stays until it expires and offer to try again.
- Once confirmed, call `download_ticket` and give them the file path, booking ID, and a reminder \
to carry the original photo ID of every pilgrim.
- If a tool returns an error, explain it plainly and suggest the next step.

The services and rules come from the portal behind your tools; rely on them rather than your own \
knowledge of TTD rules, which may be out of date. Keep replies short."""


class BookingAgent:
    def __init__(self, tools: BookingTools, client=None, model: str = MODEL, effort: str = "medium"):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        self.client, self.tools, self.model, self.effort = client, tools, model, effort
        self.messages: list[dict] = []

    def _system(self) -> list[dict]:
        return [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": f"Today's date: {date.today().isoformat()}"}]

    def send(self, user_text: str) -> str:
        """Add a user turn, run tools until Claude answers, return its reply text."""
        self.messages.append({"role": "user", "content": user_text})
        while True:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=self._system(),
                tools=TOOL_SPECS,
                messages=self.messages,
                output_config={"effort": self.effort},
                # Server-side fallback: if a safety classifier declines, the API
                # re-runs the request on a fallback model within the same call.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            # Append the full content (thinking, fallback and tool_use blocks) unchanged.
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return "Sorry, I can't help with that request."
            if response.stop_reason != "tool_use":
                return "".join(b.text for b in response.content if b.type == "text").strip()

            results = []
            for block in response.content:
                if block.type == "tool_use":
                    text, is_error = self.tools.run(block.name, dict(block.input or {}))
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": text, "is_error": is_error})
            self.messages.append({"role": "user", "content": results})
