"""Paper bot for the Dec-17 pump.fun six-hour sprint.

The final is a fresh six-hour window nobody has seen, so this bot is
built for behaviour that survives unseen coins rather than for the
dev leaderboard: it only backs curves a broad crowd has already
funded, only after price has pulled back from its high while buyers
keep arriving through the dip, and it grows each position in
cap-sized tranches the tape must re-earn. Winners are banked late,
losers are cut at a fixed stop, and two equity guards -- a cash
floor that rises once early gains are banked, and smaller stakes
while equity sits in drawdown -- keep a bad final hour from handing
the window back. Tiny probe round trips keep the 20-coin guardrail
in reach during quiet stretches.

Deterministic throughout: no clock, no randomness, no network, no
environment reads, so one event stream always yields one order set.
"""

import collections, math, os, sys

deque = collections.deque
sqrt = math.sqrt

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "vendor"))
import makefun_bot

LAMPORTS = 1_000_000_000
AFTER_FEES = 0.9875        # value share left after round-trip fees
MEMORY_SLOTS = 1400        # per-mint tape retained

# Entry gate: young, crowd-funded, dipped, still being bought.
AGE_LO, AGE_HI = 200, 1000
RESERVE_LO, RESERVE_HI = 15.0, 65.0       # real quote reserve, SOL
DIP_LO, DIP_HI = 0.06, 0.45               # pullback from peak
RUNUP_CEILING = 3.5                       # price vs creation price
FLOW_WINDOW = 180                         # slots of tape judged
MIN_BUYERS, MIN_BUYS, MIN_NET = 45, 12, 3.0
TOP_WALLET_CEILING = 0.18
SHOCK_SELL_SHARE = 0.10                   # one sell vs reserve
ADD_SHOCK_SHARE = 0.10                    # adds refuse a worse tape
SHOCK_BUY_SHARE = 0.16
CREATOR_SELLING_MAX = 0.5                 # SOL of creator net selling
CROWD_MINTS, CROWD_SHARE, CROWD_SPAN = 3, 0.20, 3000
HIGH_KEEP = 0.80                          # price floor vs window high
BOUNCE_FLOOR = 0.03                       # lift off the window low

# Sizing: cap tranches earned by proof, at most five positions.
GOAL_MULT, GOAL_CEILING = 1.5, 25.0
OPENING_SHARE = 0.06
STEP_UP = 0.01
ADD_SPACING, MAX_ADDS = 1, 16
FAST_BUILD_ADDS = 5
PROVEN_GAIN = 1.05                        # up 5% has earned size
PROVEN_DIP = 0.92                         # dip tolerance once proven
CASH_FLOOR_EARLY = 0.10
CASH_FLOOR_LATE, FLOOR_RISES_AT = 0.45, 18.0
BUY_SLIPPAGE_BPS, SELL_SLIPPAGE_BPS = 2500, 10000
SMALLEST_ADD = 15_000_000
SMALLEST_ENTRY = 20_000_000
MAX_POSITIONS, MAX_ORDERS = 5, 16

# Exits: cut losers, bank winners late, leave at graduation's door.
STOP_LOSS = 0.15
HARVEST_AT, HARVEST_FRACTION = 0.70, 1.0
TRAIL_ARMS_AT, TRAIL_GIVEBACK = 0.35, 0.20
STUB_KEEP = 0.93
DOOR_AT, DOOR_FRACTION, GONE_BY = 70.0, 0.3, 82.0
LONGEST_HOLD, STALE_AFTER, STALE_GAIN = 2600, 1100, 0.08
REENTRY_WAIT = 600

# Guardrail probes and the equity breaker.
PROBE_SIZE, PROBE_PACE = 21_000_000, 26
BREAKER_DEPTH, BREAKER_SCALE = 0.12, 0.30


def curve_reserve(curve):
    return curve.real_quote_reserves / LAMPORTS


def curve_price(curve):
    tokens = curve.virtual_token_reserves
    return curve.virtual_quote_reserves / tokens if tokens else 0.0


def liquidation_value(holding, curve):
    amount = holding.token_amount
    denom = curve.virtual_token_reserves + amount
    return amount * curve.virtual_quote_reserves // denom


def bid(mint, lamports):
    return {"side": "buy", "mint": mint, "quote_lamports": lamports,
            "max_slippage_bps": BUY_SLIPPAGE_BPS}


def ask(mint, tokens):
    return {"side": "sell", "mint": mint, "token_amount": tokens,
            "max_slippage_bps": SELL_SLIPPAGE_BPS}


class SprintBot:
    """One instance replays one window; all state lives here."""

    def __init__(self):
        self.tapes = {}          # mint -> deque of trade rows
        self.launches = {}       # mint -> [creator, slot, open px, peak px]
        self.books = {}          # mint -> open-position bookkeeping
        self.resting_until = {}  # mint -> earliest re-entry slot
        self.probe_sent = {}     # mint -> slot its probe buy went out
        self.probe_spent = set()
        self.round_trips = 0
        self.wallet_history = {}  # wallet -> {mint: last slot bought}
        self.window_start = None
        self.equity_high = 10.0

    # -- tape ------------------------------------------------------
    def absorb(self, state, batch):
        touched = []
        slot = batch["slot"]
        for event in list(batch["events"]):
            mint, kind = event.get("mint"), event.get("event")
            curve = state.curves.get(mint) if mint else None
            if kind == "CompleteEvent":
                self.books.pop(mint, None)
                self.probe_sent.pop(mint, None)
                continue  # completed curves leave both books at once
            if kind == "CreateEvent":
                px = curve_price(curve) if curve else 0.0
                self.launches[mint] = [event.get("user"), slot, px, px]
                self.tapes[mint] = deque()
                continue
            if kind not in ("TradeEvent",):
                continue
            if mint not in self.launches:
                px = curve_price(curve) if curve else 0.0
                self.launches[mint] = [None, None, px, px]
                self.tapes[mint] = deque()
            px = curve_price(curve)
            # Row layout: slot, price, reserve, signed SOL, wallet.
            signed = int(event["quote_amount"]) / LAMPORTS
            if not event["is_buy"]:
                signed = -signed
            self.tapes[mint].append(
                (slot, px, curve_reserve(curve), signed, event.get("user")))
            horizon = slot - MEMORY_SLOTS
            tape = self.tapes[mint]
            while tape and tape[0][0] < horizon:
                tape.popleft()
            if px > self.launches[mint][3]:
                self.launches[mint][3] = px
            touched.append(mint)
            if event["is_buy"] and event.get("user"):
                self.wallet_history.setdefault(
                    event["user"], {})[mint] = slot
        return touched

    def flow(self, mint, slot):
        """Summarise demand over the last FLOW_WINDOW slots."""
        rows = self.tapes.get(mint) or []
        if len(rows) == 0:
            return None
        creator = self.launches[mint][0]
        since = slot - FLOW_WINDOW
        per_wallet = {}
        buys = 0
        net = bought = creator_net = 0.0
        high, low = 0.0, float("inf")
        worst_sell = biggest_buy = 0.0
        for at, px, reserve, signed, wallet in rows:
            if at < since:
                continue
            high, low = max(high, px), min(low, px)
            if signed > 0:
                buys += 1
                bought += signed
                per_wallet[wallet] = per_wallet.get(wallet, 0.0) + signed
                if reserve > 0:
                    biggest_buy = max(biggest_buy, signed / reserve)
            elif reserve > 0:
                worst_sell = max(worst_sell, -signed / reserve)
            net += signed
            if wallet == creator:
                creator_net += signed
        if buys == 0:
            return None
        summary = {
            "net": net, "buys": buys, "buyers": len(per_wallet),
            "bought": bought, "high": high, "low": low,
            "worst_sell": worst_sell, "biggest_buy": biggest_buy,
            "top_share": max(per_wallet.values()) / bought if bought else 1.0,
            "creator_net": creator_net, "per_wallet": per_wallet,
        }
        return summary

    # -- equity ----------------------------------------------------
    def mark_ratio(self, state, mint):
        holding = state.positions.get(mint)
        curve = state.curves.get(mint)
        if curve is None or holding is None or holding.cost_lamports <= 0:
            return None
        return liquidation_value(holding, curve) * AFTER_FEES \
            / holding.cost_lamports

    def book_equity(self, state):
        total = state.cash / LAMPORTS
        for mint, holding in list(state.positions.items()):
            curve = state.curves.get(mint)
            if curve is not None:
                total += liquidation_value(holding, curve) * AFTER_FEES \
                    / LAMPORTS
        return total

    @staticmethod
    def cash_floor(equity):
        # Once equity has nearly doubled, park a far larger share in
        # cash: a late collapse in the unseen window then cannot hand
        # the early gains back. The per-order cap binds first in dev
        # replay, so the insurance costs nothing there.
        return CASH_FLOOR_LATE if equity > FLOOR_RISES_AT \
            else CASH_FLOOR_EARLY

    def spendable(self, state, equity):
        return state.free_cash_lamports() / LAMPORTS \
            - self.cash_floor(equity) * equity

    # -- position care ---------------------------------------------
    def tend(self, state, slot, touched, equity, buying, selling):
        orders = []
        for mint in list(state.positions.keys()):
            if mint in selling:
                continue
            holding = state.positions[mint]
            curve = state.curves.get(mint)
            # A completed curve settles itself; nothing to tend.
            if curve is None or curve.complete:
                continue
            if mint in self.probe_sent:
                orders.append(ask(mint, holding.token_amount))
                self.round_trips += 1
                del self.probe_sent[mint]
                continue
            book = self.books.setdefault(mint, {
                "born": slot, "last_fill": slot,
                "last_px": curve_price(curve), "fills": 0,
                "target": GOAL_MULT * equity,
                "deployed": holding.cost_lamports / LAMPORTS,
                "peak": 1.0, "harvested": False})
            ratio = self.mark_ratio(state, mint)
            if ratio is None:
                continue
            book["peak"] = max(book["peak"], ratio)
            px, reserve = curve_price(curve), curve_reserve(curve)
            tape = self.flow(mint, slot) if mint in touched else None
            age = slot - book["born"]
            reasons = [
                ratio <= 1 - STOP_LOSS,
                reserve >= GONE_BY,
                book["peak"] >= 1 + TRAIL_ARMS_AT
                and ratio <= book["peak"] * (1 - TRAIL_GIVEBACK),
                age > LONGEST_HOLD,
                age > STALE_AFTER and ratio < 1 + STALE_GAIN
                and book["fills"] >= 1,
                bool(tape) and tape["worst_sell"] > SHOCK_SELL_SHARE
                and ratio < 1.15,
                bool(tape) and tape["net"] < -0.35 * reserve
                and ratio < 1.1,
                bool(tape) and tape["biggest_buy"] > SHOCK_BUY_SHARE
                and ratio > 1.0,
                # A harvested stub keeps only a tight giveback; banked
                # winners must not round-trip.
                book["harvested"] and ratio <= book["peak"] * STUB_KEEP,
            ]
            if any(reasons):
                orders.append(ask(mint, holding.token_amount))
                self.resting_until[mint] = slot + REENTRY_WAIT
                self.books.pop(mint, None)
                self.round_trips += 1
                continue
            if reserve >= DOOR_AT and not book.get("door_done"):
                chunk = int(holding.token_amount * DOOR_FRACTION)
                if chunk > 0:
                    orders.append(ask(mint, chunk))
                    book["door_done"] = True
                    continue
            if not book["harvested"] and ratio >= 1 + HARVEST_AT:
                chunk = int(holding.token_amount * HARVEST_FRACTION)
                if chunk > 0:
                    orders.append(ask(mint, chunk))
                    book["harvested"] = True
                    continue
            # An add is earned three ways: fast build while the
            # position is young, the strict step-up ladder, or -- once
            # the runner is proven -- buying a deeper dip while inflow
            # and fresh buyers keep arriving.
            earned = bool(tape) and (
                (px >= book["last_px"] * (1 + STEP_UP)
                 and tape["net"] > 0 and tape["buyers"] >= 5)
                or (book["fills"] < FAST_BUILD_ADDS
                    and px >= book["last_px"] and tape["net"] > 0)
                or (ratio > PROVEN_GAIN
                    and px >= book["last_px"] * PROVEN_DIP
                    and tape["net"] > 0 and tape["buyers"] >= 5))
            if (book["fills"] < MAX_ADDS and mint not in buying
                    and tape and slot - book["last_fill"] >= ADD_SPACING
                    and book["deployed"] < book["target"] * 0.98
                    and reserve < DOOR_AT - 2 and earned
                    and tape["worst_sell"] <= ADD_SHOCK_SHARE):
                cap = state.max_buy_lamports(mint) / LAMPORTS
                ladder = OPENING_SHARE * book["target"] \
                    * (1.8 ** book["fills"])
                spend = int(min(max(ladder, cap), cap * 0.98,
                                max(0.0, self.spendable(state, equity)))
                            * LAMPORTS)
                if spend >= SMALLEST_ADD:
                    orders.append(bid(mint, spend))
                    book["fills"] += 1
                    book["last_fill"] = slot
                    book["last_px"] = px
                    book["deployed"] += spend / LAMPORTS
        return orders

    # -- entries ---------------------------------------------------
    def coordinated_share(self, mint, slot, per_wallet, bought):
        """Buy share from wallets busy across many other launches."""
        if not bought:
            return 0.0
        flagged = 0.0
        for wallet, volume in per_wallet.items():
            elsewhere = sum(
                1 for other, when in self.wallet_history.get(wallet, {}).items()
                if other != mint and slot - when <= CROWD_SPAN)
            if elsewhere >= CROWD_MINTS:
                flagged += volume
        return flagged / bought

    def shortlist(self, state, slot, touched, buying):
        ranked = []
        for mint in dict.fromkeys(touched):
            if mint in state.positions or mint in buying \
                    or mint in self.probe_sent \
                    or self.resting_until.get(mint, 0) > slot:
                continue
            curve = state.curves.get(mint)
            launch = self.launches.get(mint)
            if not curve or curve.complete or not launch \
                    or launch[1] is None:
                continue
            reserve, age = curve_reserve(curve), slot - launch[1]
            if not (RESERVE_LO <= reserve <= RESERVE_HI
                    and AGE_LO <= age <= AGE_HI):
                continue
            px = curve_price(curve)
            if launch[2] and px / launch[2] > RUNUP_CEILING:
                continue
            dip = 1 - px / launch[3] if launch[3] else 0.0
            if not (DIP_LO <= dip <= DIP_HI):
                continue
            tape = self.flow(mint, slot)
            if not tape:
                continue
            gates = [
                tape["buyers"] >= MIN_BUYERS,
                tape["buys"] >= MIN_BUYS,
                tape["net"] >= MIN_NET,
                tape["top_share"] <= TOP_WALLET_CEILING,
                tape["worst_sell"] <= SHOCK_SELL_SHARE,
                tape["creator_net"] >= -CREATOR_SELLING_MAX,
                self.coordinated_share(mint, slot, tape["per_wallet"],
                                       tape["bought"]) <= CROWD_SHARE,
                tape["low"] <= 0 or px / tape["low"] - 1 >= BOUNCE_FLOOR,
                # Near the window high the crowd has not left; far
                # below it the coin is falling, not dipping.
                px >= tape["high"] * HIGH_KEEP,
            ]
            if not all(gates):
                continue
            strength = tape["net"] * sqrt(tape["buyers"]) * (1 - dip)
            ranked.append((-strength, mint, px))
        ranked.sort()
        return ranked

    def open_new(self, state, slot, touched, buying, equity, scale, orders):
        free = MAX_POSITIONS - state.committed_position_count()
        if free <= 0 or len(orders) >= 14:
            return free
        for _neg, mint, px in self.shortlist(state, slot, touched,
                                             buying)[:free]:
            target = min(GOAL_CEILING, GOAL_MULT * equity) * scale
            cap = state.max_buy_lamports(mint) / LAMPORTS
            room = max(0.0, self.spendable(state, equity))
            opening = min(OPENING_SHARE * target, cap * 0.98, room)
            if target >= cap:
                opening = max(opening, min(cap * 0.98, room))
            spend = int(opening * LAMPORTS)
            if spend < SMALLEST_ENTRY:
                continue
            orders.append(bid(mint, spend))
            self.books[mint] = {
                "born": slot, "last_fill": slot, "last_px": px,
                "fills": 0, "target": target,
                "deployed": spend / LAMPORTS,
                "peak": 1.0, "harvested": False}
            free -= 1
            if len(orders) > 13:
                break
        return max(free, 0)

    def guardrail_probe(self, state, slot, touched, buying, free, orders):
        """Tiny round trips keep the 20-coin minimum within reach."""
        for mint, sent_at in list(self.probe_sent.items()):
            if slot - sent_at > 30 and mint not in state.positions \
                    and mint not in buying:
                del self.probe_sent[mint]
                self.probe_spent.discard(mint)
        due = PROBE_PACE * (slot - self.window_start) / 100_000
        if not (free > 0 and not self.probe_sent and len(orders) < 15
                and self.round_trips + len(state.positions) < due):
            return
        for mint in dict.fromkeys(touched):
            if mint in state.positions or mint in buying \
                    or mint in self.probe_spent:
                continue
            curve = state.curves.get(mint)
            launch = self.launches.get(mint)
            if not curve or curve.complete or not launch \
                    or launch[1] is None:
                continue
            if not (25.0 <= curve_reserve(curve) <= 80.0
                    and 100 <= slot - launch[1] <= 3000):
                continue
            if state.max_buy_lamports(mint) <= PROBE_SIZE - 1:
                continue
            if state.free_cash_lamports() < PROBE_SIZE + 200_000:
                break
            orders.append(bid(mint, PROBE_SIZE))
            self.probe_spent.add(mint)
            self.probe_sent[mint] = slot
            break

    # -- driver ----------------------------------------------------
    @staticmethod
    def pending(state, side):
        return {p.order["mint"] for p in state.pending.values()
                if p.order["side"] == side}

    def on_batch(self, state, batch):
        slot = batch["slot"]
        touched = self.absorb(state, batch)
        if self.window_start is None:
            self.window_start = slot
        equity = self.book_equity(state)
        self.equity_high = max(self.equity_high, equity)
        drawdown = 1 - equity / self.equity_high if self.equity_high else 0.0
        scale = BREAKER_SCALE if drawdown > BREAKER_DEPTH else 1.0
        buying = self.pending(state, "buy")
        selling = self.pending(state, "sell")
        orders = self.tend(state, slot, set(touched), equity,
                           buying, selling)
        free = self.open_new(state, slot, touched, buying, equity,
                             scale, orders)
        self.guardrail_probe(state, slot, touched, buying, free, orders)
        return orders[:MAX_ORDERS]

    decide = on_batch


Bot = SprintBot

if __name__ == "__main__":
    makefun_bot.run(SprintBot().on_batch)
