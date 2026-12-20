"""Remote-control security contract: which controls the app has, and why it has none.

The app is a single-user photo-to-text service. It takes no URL from a caller, receives no signed
webhook and opens no WebSocket, so each of the three controls in
`tests/security/_security_contract.py` is exempted below with the reason; the security ratchet
reads the markers. A feature that adds one of these surfaces replaces its marker with a test that
calls the matching check (see `test_security_contract.py.template`).
"""

# security-contract-exempt: redirect: the only outbound HTTP target is the local LLM hub URL from the gitignored webapp config file, which no API route can write (POST /api/config accepts a fixed list of fields that excludes it) and no request carries; no URL a caller names is ever fetched.

# security-contract-exempt: replay: the app serves no webhook route; every state-changing route is an authenticated request from the page, and the share-target route only redirects.

# security-contract-exempt: ticket: the app serves no WebSocket route; the page talks to it over plain HTTP requests carrying the bearer token, so no socket ticket is minted or redeemed.
