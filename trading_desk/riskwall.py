"""Plain code, zero AI. Every order passes check() when sized and again when filled."""


def check(order, book, limits, *, kind, passed, kill):
    """Return the list of reasons to block; empty means allowed."""
    bad = []
    if limits.get("mode") != "paper":
        bad.append("mode is not paper: this desk has no live broker")
    if kill:
        bad.append("KILL file exists")
    if not passed:
        bad.append("idea has no PASS in the ledger")
    side, qty, px, stop = order["side"], order["qty"], order["price"], order.get("stop")
    if side not in (1, -1) or not qty > 0 or not px > 0:
        return bad + ["malformed order"]
    if stop is None or not (px - stop) * side > 0:
        return bad + ["no valid stop"]
    if side < 0 and kind not in limits["short_allowed"]:
        bad.append(f"shorting {kind} is not allowed")
    eq = book["equity"]
    if not eq > 0:
        return bad + ["no equity"]
    eps = 1e-9
    if qty * abs(px - stop) > limits["risk_per_trade"] * eq * (1 + eps):
        bad.append("risk above per-trade limit")
    if qty * px > limits["max_position"] * eq * (1 + eps):
        bad.append("position above size limit")
    if book["gross"] + qty * px > limits["max_gross"] * eq * (1 + eps):
        bad.append("gross exposure above limit")
    if eq / book["day_start"] - 1 <= -limits["daily_loss_halt"]:
        bad.append("daily loss halt")
    if eq / book["peak"] - 1 <= -limits["max_drawdown"]:
        bad.append("drawdown halt")
    return bad


def size(price, stop_dist, equity, limits):
    """Quantity from the limits, with small headroom because equity and price move before the fill."""
    return min(0.98 * limits["risk_per_trade"] * equity / stop_dist, 0.95 * limits["max_position"] * equity / price)
