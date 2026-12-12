"""Pump.fun paper sprint bot: selective momentum entries, fast trailing exits.

Paper money only, on the make.fun agent-fun/replay/v2 harness. No real funds,
no network, no clock, no randomness: the same replay always produces the
same orders.

Why this shape (from the kit's dev window, 1,222 coins):
- Most coins die: the median coin that reaches a few SOL of real reserves is
  below its entry price minutes later, yet the median maximum excursion in
  the next ~3 minutes is roughly +35%. So the edge, if any, is in catching
  short-lived momentum and leaving quickly, not in holding.
- Round-trip fees are about 1.25% per side plus a fixed tx fee, and orders
  land 2 slots late, so tiny or slow trades cannot pay for themselves.
- The order cap is 1% of real reserves, so a coin needs real reserves of a
  few SOL before a meaningful stake (>= 0.01 SOL, the guardrail minimum for
  a counted round trip) is even possible.

Entry: a young coin (not in its first slots, not old) with 3-70 SOL of real
reserves, price up over the last ~30 seconds but not already vertical over
~2 minutes, recent buy flow dominating sell flow from several distinct
buyers, no creator sell seen, and no single huge sell in the recent window.
One shot per coin, at most 5 open positions, stake scaled by signal strength
and capped by the harness size cap.

Exit: hard take-profit, trailing stop once meaningfully in profit, stop-loss,
and a time stop: a position that has not worked within a few minutes is sold
rather than ridden to zero. If the pace of completed round trips threatens
the 20-coin guardrail late in a six-hour window, entry filters loosen in
steps; capital preservation still wins over forcing trades early.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters -------------------------------------------------------
MIN_REAL_SOL = 15.0         # only coins that already attracted real money:
                            # in the dev window these kept rising far more
                            # often than small coins, and the 1% cap allows
                            # a meaningful stake
MAX_REAL_SOL = 90.0         # up to graduation (~85 SOL real reserves)
MIN_AGE_SLOTS = 75          # let the create-slot bundle frenzy pass; coins
                            # still strong after ~16 s kept rising far more
                            # often in the dev window
MAX_AGE_SLOTS = 2700        # ~10 min: older than this, momentum is stale
MOM_WINDOW = 75             # momentum lookback
MOM_MIN = 0.05              # price must be up at least 5% over MOM_WINDOW
EXT_WINDOW = 300            # extension lookback
EXT_MAX = 1.10              # already up >110% over EXT_WINDOW: too late
FLOW_WINDOW = 150           # flow lookback
FLOW_MIN_RATIO = 2.0        # buy quote >= 2x sell quote in FLOW_WINDOW
MIN_BUYERS = 6              # distinct buyers in FLOW_WINDOW
MIN_TRADES = 10
BIG_SELL_FRAC = 0.18        # a single sell > 18% of real reserves: stay away

# --- sizing / exits ------------------------------------------------------
BASE_STAKE_SOL = 0.12
MAX_STAKE_SOL = 0.25
MIN_STAKE_SOL = 0.02        # comfortably above the 0.01 SOL round-trip bar
SCALE_OUT_AT = 1.18       # bank half the position here, once; the scale-out
                            # variant was the only dev-window config that
                            # finished above cash, so it is kept here too
TAKE_PROFIT = 1.35
TRAIL_ARM = 1.10            # trailing stop arms once +10%
TRAIL_GIVEBACK = 0.93       # exit if price falls to 93% of the peak mark
STOP_LOSS = 0.90
TIME_STOP_SLOTS = 450       # ~1.5 min without working: leave
TIME_STOP_MIN_RATIO = 1.04
MAX_HOLD_SLOTS = 3000       # ~11 min absolute cap
SLIPPAGE_BPS = 10_000       # wide: a rejected order still pays tx + failed fee

# Slots in the dev window run ~0.21 s each, so a six-hour final window is
# about 100,000 slots. Pace guardrail: aim to have the 20 counted round
# trips well before then.
PACE_DEADLINE_SLOTS = 92_000
PACE_TARGET_COINS = 22


class Coin:
    __slots__ = ("created", "creator", "hist", "flow", "creator_sold",
                 "big_sell_slot", "traded", "entry_slot", "peak_ratio",
                 "scaled")

    def __init__(self, slot):
        self.created = slot
        self.creator = None
        self.hist = deque()       # (slot, price) samples, pruned to EXT_WINDOW
        self.flow = deque()       # (slot, signed_quote, user) pruned to FLOW_WINDOW
        self.creator_sold = False
        self.big_sell_slot = -10**9
        self.traded = False
        self.entry_slot = None
        self.peak_ratio = 1.0
        self.scaled = False


coins = {}
start_slot = None
completed = set()   # mints with a finished buy (counted toward the pace)
sold = set()


def _price(curve):
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _price_at(coin, slot):
    """Latest sampled price at or before `slot`, or None if not sampled yet."""
    best = None
    for s, p in coin.hist:
        if s > slot:
            break
        best = p
    return best


def _observe(state, batch):
    slot = batch["slot"]
    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(e.get("slot", slot))
        kind = e["event"]
        if kind == "CreateEvent":
            coin.created = e.get("slot", slot)
            coin.creator = e.get("creator") or e.get("user")
        elif kind == "TradeEvent":
            curve = state.curves.get(mint)
            if curve is not None:
                p = _price(curve)
                if p is not None:
                    if not coin.hist or coin.hist[-1][0] != slot:
                        coin.hist.append((slot, p))
                    else:
                        coin.hist[-1] = (slot, p)
            try:
                quote = int(e.get("quote_amount") or 0)
            except (TypeError, ValueError):
                quote = 0
            is_buy = bool(e.get("is_buy"))
            user = e.get("user")
            coin.flow.append((slot, quote if is_buy else -quote, user))
            if not is_buy:
                if coin.creator is not None and user == coin.creator:
                    coin.creator_sold = True
                real = curve.real_quote_reserves if curve is not None else 0
                if real > 0 and quote > BIG_SELL_FRAC * real:
                    coin.big_sell_slot = slot
        # prune windows (only for coins touched now; others prune when touched)
        while coin.hist and coin.hist[0][0] < slot - EXT_WINDOW - 30:
            coin.hist.popleft()
        while coin.flow and coin.flow[0][0] < slot - FLOW_WINDOW:
            coin.flow.popleft()


def _flow_stats(coin, slot):
    buy = sell = 0
    buyers = set()
    for s, q, user in coin.flow:
        if s < slot - FLOW_WINDOW:
            continue
        if q > 0:
            buy += q
            if user:
                buyers.add(user)
        else:
            sell -= q
    return buy, sell, len(buyers)


def _entry_signal(state, mint, coin, slot, loosen):
    curve = state.curves.get(mint)
    if curve is None or curve.complete or coin.traded or coin.creator_sold:
        return None
    age = slot - coin.created
    if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
        return None
    real_sol = curve.real_quote_reserves / SOL
    if real_sol < MIN_REAL_SOL * (0.6 if loosen >= 2 else 1.0):
        return None
    if real_sol > MAX_REAL_SOL:
        return None
    if curve.trades < (5 if loosen >= 1 else MIN_TRADES):
        return None
    if slot - coin.big_sell_slot < FLOW_WINDOW:
        return None
    price = _price(curve)
    if price is None:
        return None
    past = _price_at(coin, slot - MOM_WINDOW)
    if past is None or past <= 0:
        return None
    mom = price / past - 1.0
    if mom < MOM_MIN * (0.5 if loosen >= 1 else 1.0):
        return None
    older = _price_at(coin, slot - EXT_WINDOW)
    if older is not None and older > 0 and price / older - 1.0 > EXT_MAX:
        return None
    buy, sell, buyers = _flow_stats(coin, slot)
    if buyers < (3 if loosen >= 1 else MIN_BUYERS):
        return None
    if buy <= 0 or buy < FLOW_MIN_RATIO * (0.7 if loosen >= 2 else 1.0) * max(sell, 1):
        return None
    # strength 0..1 for sizing: momentum + flow dominance + breadth
    strength = min(1.0, mom / 0.35) * 0.5
    strength += min(1.0, (buy / max(sell, 1)) / 6.0) * 0.3
    strength += min(1.0, buyers / 14.0) * 0.2
    return strength


def on_batch(state, batch):
    global start_slot
    slot = batch["slot"]
    if start_slot is None:
        start_slot = slot
    _observe(state, batch)
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    orders = []
    order_cap = caps["max_orders_per_batch"]

    # --- exits first: freeing a slot matters more than a new entry -------
    pending_sells = {p.order["mint"] for p in state.pending.values()
                     if p.order["side"] == "sell"}
    for mint in sorted(state.positions):
        if len(orders) >= order_cap or mint in pending_sells:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        coin = coins.get(mint)
        if curve is None or holding.token_amount <= 0:
            continue
        price = _price(curve)
        if price is None or holding.cost_lamports <= 0:
            continue
        # mark ratio vs average cost; fees already sit inside cost_lamports
        ratio = price * holding.token_amount / holding.cost_lamports
        if coin is not None:
            coin.peak_ratio = max(coin.peak_ratio, ratio)
            held = slot - (coin.entry_slot if coin.entry_slot is not None else slot)
            peak = coin.peak_ratio
        else:
            held, peak = 0, ratio
        exit_now = (
            curve.complete
            or ratio >= TAKE_PROFIT
            or ratio <= STOP_LOSS
            or (peak >= TRAIL_ARM and ratio <= peak * TRAIL_GIVEBACK)
            or (held >= TIME_STOP_SLOTS and ratio < TIME_STOP_MIN_RATIO)
            or held >= MAX_HOLD_SLOTS
        )
        if exit_now:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            sold.add(mint)
        elif coin is not None and not coin.scaled and ratio >= SCALE_OUT_AT:
            half = holding.token_amount // 2
            if half > 0:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": half,
                               "max_slippage_bps": SLIPPAGE_BPS})
                coin.scaled = True

    # --- pace: loosen only if the 20-coin bar is genuinely at risk -------
    elapsed = slot - start_slot
    done_coins = len(completed & sold)
    loosen = 0
    if done_coins < PACE_TARGET_COINS and elapsed < PACE_DEADLINE_SLOTS:
        # proportional pace: behind schedule early means loosen early,
        # while there is still window left to find the missing coins
        expected = PACE_TARGET_COINS * elapsed / PACE_DEADLINE_SLOTS
        if elapsed > 12_000 and done_coins < expected * 0.7:
            loosen = 1
        if elapsed > 24_000 and done_coins < expected * 0.45:
            loosen = 2

    # --- entries ----------------------------------------------------------
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    # positions we just decided to sell still occupy a slot until filled
    free = state.free_cash_lamports() - len(orders) * tx
    if slots_free > 0 and len(orders) < order_cap:
        touched = []
        seen = set()
        for e in batch["events"]:
            mint = e["mint"]
            if mint not in seen and mint not in state.positions:
                seen.add(mint)
                touched.append(mint)
        scored = []
        for mint in touched:
            coin = coins.get(mint)
            if coin is None:
                continue
            strength = _entry_signal(state, mint, coin, slot, loosen)
            if strength is not None:
                scored.append((strength, mint))
        scored.sort(key=lambda x: (-x[0], x[1]))
        for strength, mint in scored:
            if slots_free <= 0 or len(orders) >= order_cap:
                break
            cap = state.max_buy_lamports(mint)
            stake = int((BASE_STAKE_SOL + (MAX_STAKE_SOL - BASE_STAKE_SOL) * strength) * SOL)
            amount = min(cap * 98 // 100, stake)
            if amount < int(MIN_STAKE_SOL * SOL):
                continue
            if free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            coin = coins[mint]
            coin.traded = True
            coin.entry_slot = slot
            coin.peak_ratio = 1.0
            coin.scaled = False
            completed.add(mint)
            free -= amount + tx
            slots_free -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
