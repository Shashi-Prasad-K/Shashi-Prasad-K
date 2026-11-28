# Tirumala booking agent

A Claude-powered agent that takes a pilgrim from "I want darshan next Saturday for 3 people"
to a downloaded PDF ticket: it searches services and slots, logs in with OTP, collects pilgrim
details, holds the slot, takes payment and saves the ticket.

> **It runs against a mock portal and a mock payment gateway.** There is no public TTD booking
> API. The official site is built for people, with OTP login and CAPTCHA, and TTD blocks automated
> and bulk booking. Don't script or scrape it. The services, prices and rules in `portal.py` are
> sample values, not TTD's current ones.

## Flow

```
pilgrim ──chat──▶ BookingAgent (Claude, tool use)
                     │
                     ▼
               BookingTools  ── enforces order, keeps personal data local, gates payment
                │        │          │
          Portal     PaymentGateway   ticket.py
       (MockPortal)   (MockGateway)   (PDF)
```

| Step | Tool | What happens |
|---|---|---|
| 1. Search | `list_services`, `check_availability` | Services, prices, remaining tickets per slot |
| 2. Login | `login` | The program asks for the mobile number and OTP directly; the model never sees them |
| 3. Pilgrims | `collect_pilgrim_details` | Name, age, gender and photo ID typed locally; the model gets masked IDs (`AADHAAR ****9012`) |
| 4. Hold | `hold_slot` | Reserves capacity for 15 min; free services confirm immediately |
| 5. Pay | `start_payment` | Shows the amount, needs a typed `yes`, opens the gateway checkout, verifies the gateway's HMAC signature, then confirms |
| 6. Ticket | `download_ticket` | Writes `tickets/<booking_id>.pdf` |

The guard rails are code, not prompt: calling a tool out of order, paying for an expired hold
or downloading an unconfirmed ticket returns an error that the agent explains to the pilgrim.

## Run it

```bash
pip install -e ".[agent,dev]"
export ANTHROPIC_API_KEY=...
ttd-agent            # or: python -m ttd_agent
```

The mock portal prints the OTP as a fake SMS, and the mock checkout asks whether the payment
succeeded, so you can try both paths.

```bash
python -m pytest tests/test_ttd_agent.py
```

The tests cover the full paid flow, refused out-of-order steps, payment needing approval, a
failed payment then a retry, hold expiry, free services, forged payment signatures, and the
agent loop driven by a scripted fake model (no API calls).

## Going live

Each piece is behind an interface, so replace one at a time:

- **Portal**: implement the `Portal` protocol in `portal.py` only against an interface you are
  permitted to use (TTD or an authorised partner).
- **Payments**: wrap a real gateway (Razorpay, PayU...) with `create_order` / `verify`, and
  replace `_mock_checkout` in `tools.py` with a redirect to its hosted checkout plus a webhook
  or callback that delivers `order_id`, `payment_id` and `signature`. Keep the signature check
  on the server.
- **Interface**: `UserIO` is the only thing tied to the terminal; a web or WhatsApp front end
  implements `ask` and `show`, with ID numbers and OTPs entered in a form, not the chat.

The agent uses `claude-opus-5-5` at `medium` effort with server-side refusal fallback turned on
(`fallbacks="default"`). Change it with `--model` / `--effort`.
