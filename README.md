# Pump.fun Paper Sprint Bot

[![make.fun bounty](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/izuen/pump-fun-paper-sprint-6/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/izuen/pump-fun-paper-sprint-6/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

A deterministic paper-trading bot for the make.fun pump.fun replay
competition. It reads the replay protocol (`agent-fun/replay/v2`) on stdin —
a `hello` message, then `batch` messages with events, marks, fills and the
account — and answers each batch with one `reply` line of orders.

Strategy: buy early traction only (many distinct buyers, buy volume far
above sell volume, price rising but not yet vertical), in small size, at
most five open positions, never the same mint twice. Exits run on
take-profit, a trailing give-back, a stop-loss, or a time stop. If entries
pace too slowly for the 20-coin round-trip guardrail, the entry thresholds
loosen. No network, no randomness, no clock: the same replay always
produces the same orders.

Run it with Python 3.13: `python3 main.py`, speaking newline-delimited
JSON on stdin/stdout.
