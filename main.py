"""SlowDip Ramper — a pump.fun 6h paper-sprint bot (agent-fun/replay/v2).

Entry for the make.fun bounty "Pump.fun 6h Paper Sprint: Free Entry Trading
Bot Arena" (u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81).

Idea (written from scratch for this competition; lessons from earlier
pump.fun attempts are baked in as design rules, not copied code):

  * Fees are ~125 bps per side plus a fixed 105k-lamport tx fee, so a round
    trip costs ~2.5% + dust. Dust buys and churn are pure loss: every entry
    must be selective, every stake big enough that the fixed fee is noise,
    and every exit wide enough that only real moves pay.
  * Most new coins die. The only tradeable signal in the first minutes is a
    fast reserve ramp with *dispersed* retail flow: many distinct non-creator
    buyers, no single wallet dominating, net SOL flowing in, creator not
    dumping. Bundled launches (one wallet, instant spike) are skipped.
  * The first buy is a small option (0.05 SOL). Size is only added while the
    position is already in profit AND reserves and price keep climbing, so
    losers never get averaged down. Runners are let ride to a wide take
    profit; losers are cut on a wide stop, a stall, or a time limit.
  * No guardrail probes: buying random coins to hit a pace target burns fees
    and position slots. The entry filter itself must clear 20 coins.

Deterministic: no clock, no randomness, no I/O; iteration only over
insertion-ordered dicts fed by the batch stream. Diagnostics go to stderr.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line)

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL

# ---------------------------------------------------------------- parameters
# Flow window (slots) for entry signals. A Solana slot is ~0.4 s, so 90 slots
# is roughly half a minute of tape.
WINDOW = 90
# Entry: coin age in slots.
MIN_AGE = 30
MAX_AGE = 900
# Entry: real SOL reserves at decision time.
MIN_RQ_SOL = 1.5
MAX_RQ_SOL = 50.0
# Entry: price multiple vs the creation price.
MIN_MULT = 1.1
MAX_MULT = 8.0
# Entry: retail dispersion over the window.
MIN_BUYERS = 8
MIN_WINDOW_BUYS = 5
MAX_BUYER_SHARE = 0.5
MIN_NET_SOL = 0.25
# Entry: reserves must be ramping (now vs ~WINDOW slots ago).
MIN_RQ_GROWTH = 1.3
# Entry: creator dumping kills the signal.
MAX_CREATOR_SELL_SOL = 0.2
# Sizing (SOL).
FIRST_BUY_SOL = 0.05
ADD_SOL = 0.10
MAX_INVESTED_SOL = 0.40
MAX_ADDS = 3
ADD_MIN_PROFIT = 0.10       # add only while position value >= cost * 1.10
ADD_MIN_PRICE_STEP = 0.03   # ... and price >= last add price * 1.03
ADD_MIN_RQ_STEP = 0.05      # ... and reserves grew 5% since the last add
ADD_MIN_GAP_SLOTS = 20
# Exits.
TAKE_PROFIT = 0.50          # sell whole at value >= cost * 1.50
STOP_LOSS = 0.20            # sell whole at value <= cost * 0.80
MAX_HOLD_SLOTS = 1200
STALL_SLOTS = 300           # no reserve growth for this long ...
STALL_MAX_VALUE = 1.10      # ... while value < cost * 1.10 -> exit
# Re-entry.
MAX_ENTRIES = 2
COOLDOWN_SLOTS = 150
# Never spend the last of the cash: exits always need their tx fee.
CASH_RESERVE_LAMPORTS = LAMPORTS // 2
BUY_SLIP_BPS = 2000
SELL_SLIP_BPS = 10_000
# Smallest sell worth sending (a remainder below this is abandoned).
MIN_SELL_VALUE_LAMPORTS = 200_000


def price_of(curve):
    """SOL price of one token unit from virtual reserves (float, deterministic)."""
    vt = curve.virtual_token_reserves
    if vt <= 0:
        return 0.0
    return curve.virtual_quote_reserves / vt


class Coin:
    """Per-mint tape, bounded so memory stays flat over a 6h window."""

    __slots__ = (
        "mint", "created_slot", "creator", "create_price", "high_price",
        "trades", "samples", "entries", "last_exit_slot", "creator_sell_sol",
    )

    def __init__(self, mint, created_slot, creator, create_price):
        self.mint = mint
        self.created_slot = created_slot
        self.creator = creator
        self.create_price = create_price
        self.high_price = create_price
        # (slot, is_buy, sol_lamports, user)
        self.trades = deque(maxlen=400)
        # (slot, price, real_quote_lamports)
        self.samples = deque(maxlen=200)
        self.entries = 0
        self.last_exit_slot = -10 ** 9
        self.creator_sell_sol = 0

    def record_trade(self, slot, is_buy, sol, user, price, rq):
        self.trades.append((slot, is_buy, sol, user))
        self.samples.append((slot, price, rq))
        if price > self.high_price:
            self.high_price = price
        if not is_buy and user == self.creator:
            self.creator_sell_sol += sol

    def window_stats(self, now_slot):
        """Flow stats over the last WINDOW slots. Returns None if too thin."""
        cutoff = now_slot - WINDOW
        net = 0
        buy_sol = 0
        buys = 0
        per_buyer = {}
        for slot, is_buy, sol, user in self.trades:
            if slot < cutoff:
                continue
            if is_buy:
                buy_sol += sol
                buys += 1
                net += sol
                if user != self.creator:
                    per_buyer[user] = per_buyer.get(user, 0) + sol
            else:
                net -= sol
        if buys < MIN_WINDOW_BUYS or buy_sol <= 0:
            return None
        top = 0
        for v in per_buyer.values():
            if v > top:
                top = v
        return {
            "net_sol": net / LAMPORTS,
            "buyers": len(per_buyer),
            "top_share": top / buy_sol if buy_sol else 1.0,
        }

    def rq_then(self, now_slot):
        """Real quote reserves ~WINDOW slots ago (earliest sample if younger)."""
        target = now_slot - WINDOW
        best = None
        for slot, _price, rq in self.samples:
            if slot <= target:
                best = rq
            else:
                break
        if best is None and self.samples:
            best = self.samples[0][2]
        return best


class Position:
    """Bookkeeping for one open position, keyed by mint."""

    __slots__ = (
        "entry_slot", "invested", "adds", "last_add_slot", "last_add_price",
        "last_add_rq", "rq_stall_since", "peak_value",
    )

    def __init__(self, slot, invested, price, rq):
        self.entry_slot = slot
        self.invested = invested
        self.adds = 0
        self.last_add_slot = slot
        self.last_add_price = price
        self.last_add_rq = rq
        self.rq_stall_since = slot
        self.peak_value = 0.0


coins = {}       # mint -> Coin, insertion ordered
positions = {}   # mint -> Position, synced with state.positions
seen_mints = 0


def sync_positions(state):
    """Drop bookkeeping for positions the harness no longer reports, and for
    buys that were rejected (no fill coming)."""
    pending_buys = {
        p.order["mint"]
        for p in state.pending.values()
        if p.order["side"] == "buy"
    }
    for mint in list(positions):
        if mint not in state.positions and mint not in pending_buys:
            coin = coins.get(mint)
            if coin is not None:
                coin.last_exit_slot = state.slot
            del positions[mint]
        elif mint in state.positions:
            # Keep the invested cap honest against the harness's own cost.
            positions[mint].invested = max(
                positions[mint].invested,
                state.positions[mint].cost_lamports,
            )


def on_batch(state, batch):
    global seen_mints
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    now = state.slot

    # ---- fold this batch's events into the per-coin tapes ---------------
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            price = int(e["virtual_quote_reserves"]) / max(
                1, int(e["virtual_token_reserves"])
            )
            coins[mint] = Coin(
                mint, int(e["slot"]), e.get("creator", ""), price
            )
            coins[mint].samples.append(
                (int(e["slot"]), price, int(e.get("real_quote_reserves", 0)))
            )
            seen_mints += 1
            continue
        if kind == "TradeEvent":
            coin = coins.get(mint)
            if coin is None:
                # First sight through a trade: synthesise from this event.
                price = int(e["virtual_quote_reserves"]) / max(
                    1, int(e["virtual_token_reserves"])
                )
                coin = Coin(mint, int(e["slot"]), e.get("creator", ""), price)
                coins[mint] = coin
                seen_mints += 1
            sol = int(e["sol_amount"])
            price = int(e["virtual_quote_reserves"]) / max(
                1, int(e["virtual_token_reserves"])
            )
            coin.record_trade(
                int(e["slot"]), bool(e["is_buy"]), sol, e["user"],
                price, int(e["real_quote_reserves"]),
            )
        elif kind == "CompleteEvent":
            coin = coins.get(mint)
            if coin is not None:
                coin.last_exit_slot = now

    sync_positions(state)

    orders = []
    free = state.free_cash_lamports()
    slots_open = caps["max_open_positions"] - state.committed_position_count()

    # ---- exits first: free slots and cash for new entries ---------------
    for mint, holding in list(state.positions.items()):
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = price_of(curve)
        if price <= 0:
            continue
        value = holding.token_amount * price
        cost = holding.cost_lamports
        if cost <= 0:
            continue
        ratio = value / cost
        pos = positions.get(mint)
        if pos is None:
            pos = Position(now, cost, price, curve.real_quote_reserves)
            positions[mint] = pos
        if ratio > pos.peak_value:
            pos.peak_value = ratio
        # Reserve-stall tracking: reset the clock whenever reserves grow.
        if curve.real_quote_reserves >= pos.last_add_rq * 1.10:
            pos.rq_stall_since = now
            pos.last_add_rq = curve.real_quote_reserves
        # Sell already in flight? Wait for it.
        pending_sell = False
        for p in state.pending.values():
            if p.order["mint"] == mint and p.order["side"] == "sell":
                pending_sell = True
                break
        if pending_sell:
            continue
        should_sell = False
        if ratio >= 1.0 + TAKE_PROFIT:
            should_sell = True
        elif ratio <= 1.0 - STOP_LOSS:
            should_sell = True
        elif now - pos.entry_slot >= MAX_HOLD_SLOTS:
            should_sell = True
        elif (
            now - pos.rq_stall_since >= STALL_SLOTS
            and ratio < STALL_MAX_VALUE
        ):
            should_sell = True
        if should_sell:
            if value < MIN_SELL_VALUE_LAMPORTS:
                # Dust: abandon rather than burn a tx fee chasing it.
                continue
            if len(orders) >= caps["max_orders_per_batch"]:
                continue
            orders.append({
                "side": "sell", "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SELL_SLIP_BPS,
            })
            continue
        # ---- pyramid: add only into strength ---------------------------
        if (
            pos.adds < MAX_ADDS
            and pos.invested < MAX_INVESTED_SOL * LAMPORTS
            and ratio >= 1.0 + ADD_MIN_PROFIT
            and price >= pos.last_add_price * (1.0 + ADD_MIN_PRICE_STEP)
            and curve.real_quote_reserves
            >= pos.last_add_rq * (1.0 + ADD_MIN_RQ_STEP)
            and now - pos.last_add_slot >= ADD_MIN_GAP_SLOTS
            and not curve.complete
        ):
            cap = state.max_buy_lamports(mint)
            room = MAX_INVESTED_SOL * LAMPORTS - pos.invested
            amount = min(ADD_SOL * LAMPORTS, cap, room)
            if (
                amount >= 0.01 * LAMPORTS
                and len(orders) < caps["max_orders_per_batch"]
                and free >= amount + tx
            ):
                orders.append({
                    "side": "buy", "mint": mint,
                    "quote_lamports": int(amount),
                    "max_slippage_bps": BUY_SLIP_BPS,
                })
                free -= amount + tx
                pos.adds += 1
                pos.last_add_slot = now
                pos.last_add_price = price
                pos.last_add_rq = curve.real_quote_reserves
                pos.invested += int(amount)

    # ---- entries ---------------------------------------------------------
    if slots_open > 0:
        for e in batch["events"]:
            if slots_open <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            mint = e["mint"]
            coin = coins.get(mint)
            if coin is None:
                continue
            if mint in state.positions or mint in positions:
                continue
            if coin.entries >= MAX_ENTRIES:
                continue
            if now - coin.last_exit_slot < COOLDOWN_SLOTS:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            age = now - coin.created_slot
            if age < MIN_AGE or age > MAX_AGE:
                continue
            rq_sol = curve.real_quote_reserves / LAMPORTS
            if rq_sol < MIN_RQ_SOL or rq_sol > MAX_RQ_SOL:
                continue
            price = price_of(curve)
            if price <= 0 or coin.create_price <= 0:
                continue
            mult = price / coin.create_price
            if mult < MIN_MULT or mult > MAX_MULT:
                continue
            if coin.creator_sell_sol / LAMPORTS > MAX_CREATOR_SELL_SOL:
                continue
            stats = coin.window_stats(now)
            if stats is None:
                continue
            if stats["net_sol"] < MIN_NET_SOL:
                continue
            if stats["buyers"] < MIN_BUYERS:
                continue
            if stats["top_share"] > MAX_BUYER_SHARE:
                continue
            rq_old = coin.rq_then(now)
            if rq_old is None or rq_old <= 0:
                continue
            if curve.real_quote_reserves < rq_old * MIN_RQ_GROWTH:
                continue
            cap = state.max_buy_lamports(mint)
            if cap < 0.01 * LAMPORTS:
                continue
            amount = min(FIRST_BUY_SOL * LAMPORTS, cap)
            if free < amount + tx + CASH_RESERVE_LAMPORTS:
                continue
            orders.append({
                "side": "buy", "mint": mint,
                "quote_lamports": int(amount),
                "max_slippage_bps": BUY_SLIP_BPS,
            })
            free -= amount + tx
            slots_open -= 1
            coin.entries += 1
            positions[mint] = Position(
                now, int(amount), price, curve.real_quote_reserves
            )

    return orders


def on_done(state, done):
    sys.stderr.write(
        "slowdip-ramper done: coins seen %d, positions open %d\n"
        % (seen_mints, len(state.positions))
    )


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)
