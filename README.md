# Dip Harvester — Solana 1H Contrarian Paper Bot

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/Samot72/u-bryanphan-solana-1h-bar-paper-00ada55c-entry/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/Samot72/u-bryanphan-solana-1h-bar-paper-00ada55c-entry/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c)

A deterministic paper-trading bot for make.fun's `solana-bars-1h` template
(`agent-fun/bars-replay/v1`, ranked by net PnL over a forward 72h window of
1-hour bars for FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF).

## Why contrarian?

On the published dev window, hourly Solana bars mean-revert at the 6-12h
horizon: assets down hard over 6-12h tended to bounce over the next 6h,
while assets up hard over 6h tended to give it back. A momentum/rotation
bot churned the 10 bps fee + 5 bps slippage + pool impact on every side and
lost heavily; buying washed-out dips and harvesting the bounce was the
profitable side, in the down-trending dev window and in its mirror image.

## Strategy

Long only, no leverage, at most 4 positions of about 20% of equity each
(under the 25% weight cap):

- **Enter** a symbol down at least 2.5% over 6h or 4% over 12h, unless the
  last bar is still crashing (down more than 2% in 1h). When the whole
  market is rising (median 12h return above 1.5%), a milder 1% pullback in
  an uptrend also qualifies, so the bot participates instead of sitting in
  cash while buy-and-hold runs away.
- **Average down** once, with a 0.7x tranche, if the position falls another
  1.5% and the dip signal still holds.
- **Exit** at +3.5% take-profit, -5% stop-loss, a trailing exit after +2.5%
  was seen and 1.8 points are given back, or after 30 bars.
- **Guardrail insurance:** if filled trades plus open positions project to
  fewer than 10 by bars 24/36/48/58, the most-dipped symbols are bought in
  smaller size with a 6-bar timeout, so the minimum-8-trades rule is met
  even in a flat, quiet window (verified: a flat synthetic window still
  makes 10 trades for about $24 of costs on $10,000).
- Orders carry a 350 bps slippage cap: a gap through the signal price is
  refused and re-decided next bar instead of chased.

The bot is a pure function of the bars it receives — no clock, no
randomness, no network, no environment reads — so the harness's two runs
produce byte-identical action logs.

## Local results (dev window, own replay simulator)

- Dev window (136 bars): about **+$592** on $10,000 (buy-and-hold about
  -$861), 39 trades, max drawdown about 4%.
- First 72 bars: about +$569; last 72 bars: about -$36.
- Mirror-image window (returns inverted): about +$678 over 136 bars.
- Rolling 72-bar windows: at least 10 trades in every window checked.

## Run

The grader runs `python3 -P -s /bot/main.py`; `main.py` speaks the
bars-replay protocol on stdin/stdout via the vendored `vendor/makefun_bars.py`
shim from the official kit. Python 3.13 standard library only. To grade it
locally against the dev window, run the kit's
`node cli/makefun.mjs grade-local --kit . --bot <this repository> --driver docker`.

## License

MIT — see [LICENSE](LICENSE).
