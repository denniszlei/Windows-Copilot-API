"""Server configuration — shared constants."""

import os

# Default model id when a request does not name one (alias of Auto/Magic).
# Named models (auto/quick/think-deeper/mai-flash/gpt-6.2/gpt-6.2-sol) map to
# wire tones in copilot.protocol.MODEL_TONES.
MODEL_NAME = "copilot"

# Consumer tier sent on the chat socket: 'premium' (Microsoft 365 Premium),
# 'free', or 'paid_consumer'. See copilot.protocol.hub_params.
COPILOT_TIER = os.environ.get("COPILOT_TIER", "premium")
COPILOT_LOCALE = os.environ.get("COPILOT_LOCALE", "en-us")

# Optional API key clients must present on /v1/* endpoints, as
# 'Authorization: Bearer <key>' or 'x-api-key: <key>'. Empty/unset accepts any
# (or no) key — local-only convenience; set it before exposing the server.
API_KEY = (os.environ.get("API_KEY") or os.environ.get("COPILOT_API_KEY") or "").strip()

# Self-imposed rate limit (Copilot publishes none). Tune to whatever ceiling the
# probe in tests/ratelimit.py shows your account tolerates.
#   RATE_LIMIT_RPM   requests/minute the bridge will accept; 0 disables limiting.
#   RATE_LIMIT_BURST max requests allowed back-to-back before pacing kicks in.
# Default 12 rpm sits safely below the ~15 rpm where one account starts seeing
# upstream 502s, so the limiter only bites when callers try to exceed that.
RATE_LIMIT_RPM = float(os.environ.get("RATE_LIMIT_RPM", "12"))  # 12 rpm ≈ 5s per call
RATE_LIMIT_BURST = int(os.environ.get("RATE_LIMIT_BURST", "4"))
