# Trading desk

Eight small bots that look for trading rules every night, try to disprove them, and paper trade whatever survives.
Built from the "Build a trading team" blueprint. **Paper only: there is no live broker code.** Not financial advice.

## Run it

```
pip install -r trading_desk/requirements.txt
python trading_desk night     # the whole pipeline once, now
python trading_desk daemon    # stay on, each bot at its time (UTC)
python trading_desk brief     # latest morning brief
python trading_desk dashboard # rebuild desk/dashboard.html (Japanese)
python trading_desk status
python trading_desk kill      # write desk/KILL: no new trades
python -m pytest trading_desk/tests
```

To run with your computer off, merge to `main`. `.github/workflows/trading-desk.yml` then asks to wake every 15 minutes (GitHub may delay or skip some), runs what is due and
commits results to the `desk-state` branch. That branch is as public as the repository. To stop it under GitHub Actions,
disable the workflow, or add a file `desk/KILL` on `desk-state`.

`dashboard.html` is the dashboard page. Every tick writes a filled copy to `desk/dashboard.html`. Once merged, GitHub Pages
serves the page at `/trading_desk/dashboard.html`, where it loads the newest `desk-state` data.

## The night (UTC)

| Time | Bot | Does | Writes |
|---|---|---|---|
| 22:00 | SCOUT | reads price, volume, headlines, funding and open interest; keeps at most 10 leads | `leads/` |
| 23:00 | ANALYST | one card per lead: market, rule, who pays, data, costs; drops ideas that can't beat costs | `ideas/` |
| 00:30 | QUANT | backtests on the oldest 70% at double costs | `trials.csv` |
| 02:30 | SKEPTIC | re-downloads prices, opens the locked 30% once, runs six gates | `ledger.csv` |
| 05:30 | RISK | sizes each PASS from `risk.yaml` | `book.json` |
| every wake-up | EXECUTOR | fills paper orders, runs stops, logs planned vs filled | `journal.jsonl` |
| 07:00 | CHIEF | one brief | `briefs/` |
| every 4 h | AUDITOR | missed runs, cash against journal, limit changes; writes `KILL` | `health.json` |
| Sunday 12:00 | lesson | one proposal from the week's fills; changes nothing itself | `lessons.jsonl` |

## Six gates, one fail is a KILL

Rerun within 1% (or 0.005 Sharpe); Sharpe at least 0.5 on unseen data; t above 3.0, rising with every idea tried;
deflated Sharpe at least 0.95; profit at double costs; 100+ trades with both halves positive.

## Change it

- `config.yaml`: markets, costs, times, paper account size, event dates (update these by hand).
- `desk/risk.yaml`: 0.5% risk a trade, no new trades after -2% on the day, stop at a 15% drawdown, no leverage.
- `rules.py`: the rule menu. Add families before testing them. Don't adjust one because of its result.

## Known limits

- **X is not read.** The desk has no X access, so every brief marks it NOT VERIFIED.
- The bots are fixed code, not language models. They test a set menu of rules and do not invent new ones. When the menu
  is used up, the brief says so.
- SCOUT ranks by today's market, which overlaps the locked data. A trend that is hot now has probably done well recently, so
  its exam is slightly easier. Only paper results after a PASS are truly unseen.
- Funding after the last monthly Binance file is rebuilt from premium data (0.99+ correlation with actual November 2026
  funding) and marked `est.`
- `KILL` blocks every new trade, but protective stops and exits still run. The blueprint stops every order; that would
  leave open positions with no stop.
- Crypto fills at the price when EXECUTOR runs, hours after the daily open the backtest assumes. The journal logs that gap.
- The watchlist is made of markets that exist today, which flatters any backtest.
