#!/usr/bin/env python3
"""Paper-trading bot for the pump.fun replay protocol (agent-fun/replay/v2).

Reads a hello message, then batch messages (events, marks, fills, account)
on stdin, and answers every batch with one reply line holding its orders.
Strategy: buy early traction only -- many distinct buyers, buy volume far
above sell volume, price already rising but not yet vertical -- in small
size, at most five positions, and exit on take-profit, a trailing give-back,
a stop-loss, or a time stop. Deterministic: no clock, no randomness.
"""
import json
import math
import sys
from collections import deque

LAMPORTS = 1_000_000_000
MAX_POSITIONS = 5
BASE_SIZE = 120_000_000          # 0.12 SOL per entry
MIN_SIZE = 20_000_000            # safely above the 0.01 SOL round-trip bar
TAKE_PROFIT = 0.60
TRAIL_ARM = 0.35
TRAIL_GIVEBACK = 0.72
STOP_LOSS = -0.08
SOFT_AGE_SLOTS = 1800
HARD_AGE_SLOTS = 4800


class Mint:
    __slots__ = ("price", "real_sol", "trades", "buyers", "window",
                 "first_slot", "last_slot", "complete")

    def __init__(self, slot):
        self.price = 0.0
        self.real_sol = 0
        self.trades = 0
        self.buyers = set()
        self.window = deque(maxlen=48)
        self.first_slot = slot
        self.last_slot = slot
        self.complete = False


def main():
    mints = {}
    traded = set()
    entry_slot = {}
    peak_ratio = {}
    pending_buy = {}    # mint -> slot the order was sent
    pending_sell = {}   # mint -> slot the order was sent
    counter = 0
    start_slot = None
    max_positions = MAX_POSITIONS
    max_order_bps = 100

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            caps = msg.get("caps") or {}
            max_positions = min(MAX_POSITIONS,
                                int(caps.get("max_open_positions", MAX_POSITIONS)))
            max_order_bps = int(caps.get("max_order_bps_of_real_reserve", 100))
            continue
        if kind == "done":
            break
        if kind != "batch":
            continue

        seq = msg.get("seq", 0)
        slot = int(msg.get("slot", 0))
        if start_slot is None:
            start_slot = slot
        # The guardrail needs round trips on 20+ coins inside one short
        # final window, so if entries are pacing too slowly, loosen up.
        relaxed = len(traded) < 6 + (slot - start_slot) // 3000
        account = msg.get("account") or {}
        cash = int(account.get("cash_lamports", 0))
        positions = {p["mint"]: p for p in account.get("positions", [])}

        for fill in msg.get("fills", []):
            mint = fill.get("mint")
            if fill.get("side") == "buy":
                pending_buy.pop(mint, None)
                if fill.get("status") == "filled":
                    entry_slot.setdefault(mint, slot)
            elif fill.get("side") == "sell":
                pending_sell.pop(mint, None)
                if fill.get("status") == "filled":
                    entry_slot.pop(mint, None)
                    peak_ratio.pop(mint, None)

        for ev in msg.get("events", []):
            mint = ev.get("mint")
            if not mint:
                continue
            state = mints.get(mint)
            if state is None:
                state = mints[mint] = Mint(slot)
            if ev.get("event") == "CompleteEvent":
                state.complete = True
                continue
            if ev.get("event") != "TradeEvent":
                continue
            vsol = int(ev.get("virtual_sol_reserves", 0))
            vtok = int(ev.get("virtual_token_reserves", 0))
            if vsol > 0 and vtok > 0:
                state.price = vsol / vtok
            state.real_sol = int(ev.get("real_sol_reserves", state.real_sol))
            state.trades += 1
            state.last_slot = slot
            sol = int(ev.get("sol_amount", 0))
            is_buy = bool(ev.get("is_buy"))
            if is_buy and ev.get("user"):
                if len(state.buyers) < 400:
                    state.buyers.add(ev["user"])
            state.window.append((slot, is_buy, sol, state.price))

        for mark in msg.get("marks", []):
            mint = mark.get("mint")
            state = mints.get(mint)
            if state is None:
                state = mints[mint] = Mint(slot)
            vsol = int(mark.get("virtual_quote_reserves", 0))
            vtok = int(mark.get("virtual_token_reserves", 0))
            if vsol > 0 and vtok > 0:
                state.price = vsol / vtok
            state.real_sol = int(mark.get("real_quote_reserves", state.real_sol))

        # Orders the harness never answered stop blocking a slot.
        for pending in (pending_buy, pending_sell):
            for mint in [m for m, s in pending.items() if slot - s > 120]:
                del pending[mint]

        orders = []

        # Exits first: free slots before considering new entries.
        for mint in sorted(positions):
            if mint in pending_sell and slot - pending_sell[mint] < 25:
                continue
            pos = positions[mint]
            tokens = int(pos.get("token_amount", 0))
            cost = int(pos.get("cost_lamports", 0))
            state = mints.get(mint)
            if tokens <= 0 or cost <= 0 or state is None or state.price <= 0:
                continue
            ratio = tokens * state.price / cost - 1.0
            peak = max(peak_ratio.get(mint, ratio), ratio)
            peak_ratio[mint] = peak
            age = slot - entry_slot.get(mint, slot)
            exit_now = (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or (peak >= TRAIL_ARM and ratio <= peak * TRAIL_GIVEBACK)
                or (age >= SOFT_AGE_SLOTS and ratio < 0.08)
                or age >= HARD_AGE_SLOTS
                or state.complete
            )
            if exit_now:
                counter += 1
                orders.append({
                    "side": "sell",
                    "client_id": f"s{counter}",
                    "mint": mint,
                    "token_amount": str(tokens),
                    "max_slippage_bps": 1500,
                })
                pending_sell[mint] = slot

        # Entries: early traction, small size, never the same mint twice
        # (the guardrail wants round trips on at least 20 distinct coins).
        open_count = len(positions) + len(
            [m for m in pending_buy if m not in positions])
        if open_count < max_positions and cash > MIN_SIZE:
            candidates = []
            for mint, state in mints.items():
                if (mint in traded or mint in positions or mint in pending_buy
                        or state.complete or state.price <= 0):
                    continue
                if slot - state.last_slot > 40:
                    continue
                if state.trades < (12 if relaxed else 25):
                    continue
                if len(state.buyers) < (6 if relaxed else 12):
                    continue
                low = 1.5 if relaxed else 5
                high = 60 if relaxed else 35
                if not (low * LAMPORTS <= state.real_sol <= high * LAMPORTS):
                    continue
                buy_sol = sum(s for _, b, s, _ in state.window if b)
                sell_sol = sum(s for _, b, s, _ in state.window if not b)
                need = 2 if relaxed else 5
                ratio = 3 if relaxed else 5
                if buy_sol < need * LAMPORTS:
                    continue
                if buy_sol < ratio * sell_sol + LAMPORTS:
                    continue
                prices = [p for _, _, _, p in state.window if p > 0]
                if len(prices) < 8:
                    continue
                momentum = prices[-1] / prices[0]
                floor = 1.08 if relaxed else 1.15
                if not (floor <= momentum <= 2.0):
                    continue
                score = (math.log1p(buy_sol / LAMPORTS)
                         * math.log(momentum)
                         * min(len(state.buyers), 40))
                candidates.append((score, mint))
            candidates.sort(reverse=True)
            for score, mint in candidates:
                if open_count >= max_positions or len(orders) >= 16:
                    break
                state = mints[mint]
                size = BASE_SIZE
                if score > 60:
                    size = 200_000_000
                elif score < 20:
                    size = 80_000_000
                cap = state.real_sol * max_order_bps // 10000
                size = min(size, cap, cash // 2)
                if size < MIN_SIZE:
                    continue
                counter += 1
                orders.append({
                    "side": "buy",
                    "client_id": f"b{counter}",
                    "mint": mint,
                    "quote_lamports": str(size),
                    "max_slippage_bps": 1200,
                })
                pending_buy[mint] = slot
                traded.add(mint)
                entry_slot[mint] = slot
                cash -= size
                open_count += 1

        sys.stdout.write(json.dumps(
            {"type": "reply", "seq": seq, "orders": orders}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
