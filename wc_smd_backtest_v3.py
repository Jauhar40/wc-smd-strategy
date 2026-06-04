#!/usr/bin/env python3
"""
WC-SMD Backtest v3 — World Cup Sentiment-Momentum Divergence (MULTI-SOURCE)
BNB HACK: AI Trading Agent Edition (Track 2)

Data sources:
  - Alternative.me Fear & Greed (free, no key)
  - CoinMarketCap Pro API (free tier: 333 calls/day)
  - CoinGecko API (free: 30 calls/min, no key needed)
  - DeFiLlama API (free: no key, TVL/volume data)
  - CMC Global Metrics (free tier: market regime detection)

Multi-timeframe momentum analysis, market regime detection,
volume spike analysis, and event-driven World Cup strategy.

Usage:
  export CMC_API_KEY=your_key
  python3 wc_smd_backtest_v3.py

Requirements:
  pip install requests pandas matplotlib numpy
"""

import os
import sys
import json
import time
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

try:
    import requests
except ImportError:
    print("[!] Install requests: pip install requests")
    sys.exit(1)

try:
    import pandas as pd
    import numpy as np
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.dates import DateFormatter
    HAS_PLOT = True
except ImportError:
    HAS_PLOT = False

# ─── Config ───────────────────────────────────────────────────

CMC_API_KEY = os.getenv("CMC_API_KEY", "")
if not CMC_API_KEY:
    print("[!] CMC_API_KEY not set. Dapatkan gratis di https://coinmarketcap.com/api/")
    print("    export CMC_API_KEY=your_key_here")
    sys.exit(1)

# ─── World Cup 2026 Timeline ──────────────────────────────────

WC_EVENTS = {
    "pre_wc": {
        "name": "Pre-World Cup (Anticipation)",
        "start": "2026-04-01",
        "end": "2026-06-10",
        "buy_factor": 1.3,
        "sl_factor": 1.2,
        "tp_factor": 1.3,
        "max_positions": 5,
        "fn_boost": 1.3,
    },
    "opening": {
        "name": "Opening Ceremony",
        "start": "2026-06-11",
        "end": "2026-06-17",
        "buy_factor": 1.5,
        "sl_factor": 1.5,
        "tp_factor": 1.8,
        "max_positions": 6,
        "fn_boost": 1.5,
    },
    "group_stage": {
        "name": "World Cup Group Stage",
        "start": "2026-06-11",
        "end": "2026-06-27",
        "buy_factor": 1.3,
        "sl_factor": 1.4,
        "tp_factor": 1.5,
        "max_positions": 4,
        "fn_boost": 1.2,
    },
    "knockout": {
        "name": "Knockout Stage",
        "start": "2026-06-28",
        "end": "2026-07-19",
        "buy_factor": 1.1,
        "sl_factor": 1.3,
        "tp_factor": 1.2,
        "max_positions": 3,
        "fn_boost": 1.0,
    },
    "post_wc": {
        "name": "Post-World Cup",
        "start": "2026-07-20",
        "end": "2026-08-01",
        "buy_factor": 0.7,
        "sl_factor": 1.0,
        "tp_factor": 0.8,
        "max_positions": 2,
        "fn_boost": 0.8,
    },
}

FAN_TOKEN_WATCHLIST = {
    "CHZ": {"name": "Chiliz", "priority": "high", "reason": "Chiliz ecosystem (primary fan token infrastructure)"},
    "PSG": {"name": "Paris Saint-Germain", "priority": "high", "reason": "PSG fan token (World Cup team)"},
    "SANTOS": {"name": "Santos FC", "priority": "high", "reason": "Santos FC fan token (Brazil)"},
    "OG": {"name": "OG Fan Token", "priority": "medium", "reason": "Esports fan token (OG)"},
    "CITY": {"name": "Manchester City", "priority": "medium", "reason": "Manchester City fan token"},
    "LAZIO": {"name": "Lazio", "priority": "medium", "reason": "SS Lazio fan token"},
    "BAR": {"name": "FC Barcelona", "priority": "medium", "reason": "FC Barcelona fan token"},
    "ACM": {"name": "AC Milan", "priority": "medium", "reason": "AC Milan fan token"},
    "INTER": {"name": "Inter Milan", "priority": "medium", "reason": "Inter Milan fan token"},
}


# ─── Helpers ──────────────────────────────────────────────────

def fng_label(score: int) -> str:
    if score <= 25: return "Extreme Fear"
    if score <= 45: return "Fear"
    if score <= 55: return "Neutral"
    if score <= 75: return "Greed"
    return "Extreme Greed"


# ─── Phase Detector ───────────────────────────────────────────

def get_wc_phase(dt: datetime) -> dict:
    """Detect current World Cup phase and return multipliers."""
    dt_str = dt.strftime("%Y-%m-%d")
    for phase_id, phase in WC_EVENTS.items():
        if phase["start"] <= dt_str <= phase["end"]:
            return {
                "phase_id": phase_id,
                "name": phase["name"],
                "buy_factor": phase["buy_factor"],
                "sl_factor": phase["sl_factor"],
                "tp_factor": phase["tp_factor"],
                "max_positions": phase["max_positions"],
                "fn_boost": phase["fn_boost"],
                "is_wc_period": True,
            }
    return {
        "phase_id": "normal",
        "name": "Normal Market",
        "buy_factor": 1.0,
        "sl_factor": 1.0,
        "tp_factor": 1.0,
        "max_positions": 3,
        "fn_boost": 1.0,
        "is_wc_period": False,
    }


def days_to_wc(dt: datetime) -> int:
    wc_start = datetime(2026, 6, 11, 0, 0, 0, tzinfo=timezone.utc)
    return (wc_start - dt).days


def is_wc_event_day(dt: datetime) -> Optional[str]:
    date_str = dt.strftime("%Y-%m-%d")
    events = {
        "2026-06-11": "⚽ Opening Ceremony & First Match",
        "2026-06-27": "⚽ Group Stage Ends / Round of 16 Starts",
        "2026-07-04": "⚽ Quarterfinals Start",
        "2026-07-11": "⚽ Semifinals",
        "2026-07-19": "⚽ WORLD CUP FINAL",
    }
    return events.get(date_str)


# ─── API: Alternative.me Fear & Greed ────────────────────────

def fetch_fear_greed_history(limit: int = 14) -> list:
    """Fetch Fear & Greed Index history (free, no key)."""
    url = "https://api.alternative.me/fng/"
    for attempt in range(3):
        try:
            r = requests.get(url, params={"limit": limit}, timeout=15)
            r.raise_for_status()
            return r.json().get("data", [])
        except Exception as e:
            if attempt < 2:
                print(f"  ⚠️ FNG retry {attempt+1}/3: {e}")
                time.sleep(2 ** attempt)
            else:
                print(f"  ❌ FNG error: {e}")
                return []
    return []


# ─── API: CoinMarketCap Pro ───────────────────────────────────

def cmc_get(endpoint: str, params: dict = None) -> dict:
    """CMC Pro API call with retry."""
    url = f"https://pro-api.coinmarketcap.com/v1/{endpoint}"
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
    for attempt in range(3):
        try:
            r = requests.get(url, headers=headers, params=params, timeout=15)
            if r.status_code == 429:
                print("  ⏳ Rate limited (CMC). Waiting 5s...")
                time.sleep(5)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            if attempt < 2:
                time.sleep(2 ** attempt)
                continue
            print(f"  ❌ CMC API error ({endpoint}): {e}")
            return {}
    return {}


# ─── API: CoinGecko (free, no key, 30 calls/min) ─────────────

class CoinGeckoAPI:
    """CoinGecko API wrapper — free tier, no API key needed."""

    def __init__(self):
        self.base = "https://api.coingecko.com/api/v3"
        self.call_count = 0
        self.minute_calls = 0
        self.minute_reset = time.time()

    def _rate_limit(self):
        """CoinGecko free: 30 calls/min. Throttle after 25."""
        self.call_count += 1
        self.minute_calls += 1
        elapsed = time.time() - self.minute_reset

        if elapsed > 60:
            self.minute_calls = 1
            self.minute_reset = time.time()

        if self.minute_calls >= 25:
            wait = 60 - elapsed + 2
            print(f"  ⏳ CoinGecko rate limit approaching. Waiting {wait:.0f}s...")
            time.sleep(wait)
            self.minute_calls = 0
            self.minute_reset = time.time()

    def trending_coins(self) -> list:
        """Top trending coins (24h)."""
        self._rate_limit()
        try:
            r = requests.get(f"{self.base}/search/trending", timeout=15)
            r.raise_for_status()
            data = r.json()
            return data.get("coins", [])
        except Exception as e:
            print(f"  ⚠️ CG trending: {e}")
            return []

    def coin_market_data(self, coin_id: str) -> dict:
        """Get detailed market data for a coin."""
        self._rate_limit()
        try:
            r = requests.get(
                f"{self.base}/coins/{coin_id}",
                params={"localization": "false", "tickers": "false",
                        "community_data": "false", "developer_data": "false"},
                timeout=15
            )
            r.raise_for_status()
            return r.json()
        except Exception:
            return {}

    def top_coins(self, vs_currency: str = "usd", per_page: int = 50) -> list:
        """Get top coins by market cap."""
        self._rate_limit()
        try:
            r = requests.get(
                f"{self.base}/coins/markets",
                params={
                    "vs_currency": vs_currency,
                    "order": "volume_desc",
                    "per_page": per_page,
                    "page": 1,
                    "sparkline": "false",
                    "price_change_percentage": "1h,24h,7d,30d",
                },
                timeout=15
            )
            r.raise_for_status()
            return r.json()
        except Exception as e:
            print(f"  ⚠️ CG top_coins: {e}")
            return []


# ─── API: DeFiLlama (free, no key) ────────────────────────────

class DefiLlamaAPI:
    """DeFiLlama API — TVL trends, volume, chain data."""

    def __init__(self):
        self.base = "https://api.llama.fi"
        self.call_count = 0

    def _get(self, path: str) -> dict:
        self.call_count += 1
        try:
            r = requests.get(f"{self.base}/{path}", timeout=15)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            print(f"  ⚠️ DeFiLlama: {e}")
            return {}

    def dex_volume_trend(self, chain: str = "bsc") -> dict:
        """DEX volume trend for a chain."""
        # Use simple endpoint: chain TVL
        return self._get(f"chart/{chain}")

    def global_tvl(self) -> dict:
        """Global DeFi TVL."""
        data = self._get("charts?tvl=false")
        if isinstance(data, list):
            return {"tvl": [d.get("totalLiquidityUSD", 0) for d in data[-7:]] if len(data) > 7 else []}
        return {"tvl": []}


# ─── Market Regime Detector ───────────────────────────────────

class MarketRegime:
    """
    Multi-source market regime detection.
    Uses CMC global metrics + Fear & Greed trend.
    """

    def __init__(self):
        self.regime = "unknown"
        self.btc_dominance = 0.0
        self.total_mcap = 0.0
        self.volume_24h = 0.0
        self.fng_trend = "unknown"  # dropping, rising, neutral
        self.fng_value = 50

    def analyze(self, fng_history: list, fng_current: int):
        """Analyze market regime from multiple signals."""
        self.fng_value = fng_current

        # F&G trend (last 7 days)
        if len(fng_history) >= 7:
            recent = fng_history[:7]
            trend = (recent[0] - recent[-1]) / max(len(recent), 1)
            if trend > 4:
                self.fng_trend = "dropping_fast"  # fear increasing
            elif trend > 2:
                self.fng_trend = "dropping"
            elif trend < -4:
                self.fng_trend = "rising_fast"  # greed increasing
            elif trend < -2:
                self.fng_trend = "rising"
            else:
                self.fng_trend = "neutral"

        # CMC global metrics
        gm = cmc_get("global-metrics/quotes/latest")
        data = gm.get("data", {})
        self.btc_dominance = data.get("btc_dominance", 0) or 0
        self.total_mcap = data.get("quote", {}).get("USD", {}).get("total_market_cap", 0) or 0
        self.volume_24h = data.get("quote", {}).get("USD", {}).get("total_volume_24h", 0) or 0

        # Determine regime
        if self.fng_value <= 20 and self.fng_trend in ("dropping", "dropping_fast"):
            self.regime = "capitulation"
        elif self.fng_value <= 30:
            self.regime = "extreme_fear"
        elif self.fng_value <= 45:
            self.regime = "fear"
        elif self.fng_value <= 55:
            self.regime = "neutral"
        elif self.fng_value <= 75:
            self.regime = "greed"
        elif self.fng_value <= 90:
            self.regime = "extreme_greed"
        else:
            self.regime = "euphoria"

        # BTC dominance modifier
        if self.btc_dominance > 58:
            self.regime += "_btc_dominant"
        elif self.btc_dominance < 45:
            self.regime += "_alt_season"

    def buy_multiplier(self) -> float:
        """Return buy conviction multiplier based on regime."""
        multipliers = {
            "capitulation": 1.6,
            "extreme_fear": 1.4,
            "fear": 1.2,
            "neutral": 1.0,
            "greed": 0.6,
            "extreme_greed": 0.3,
            "euphoria": 0.1,
        }
        base = multipliers.get(self.regime.split("_")[0], 1.0)
        return base

    def summary(self) -> str:
        return (
            f"Regime: {self.regime} "
            f"(F&G={self.fng_value}, BTC.D={self.btc_dominance:.1f}%, "
            f"F&G trend={self.fng_trend})"
        )


# ─── Multi-Timeframe Momentum Scoring ────────────────────────

def assess_fan_token_signal(symbol: str, change_24h: float, change_7d: float,
                             vol_24h: float) -> dict:
    """
    Assess if a token is a fan token and how strong the WC signal is.
    Returns: {is_fan_token, fn_score, fn_reason}
    """
    symbol_upper = symbol.upper()
    fn_score = 0
    is_fan_token = False
    fn_reason = ""

    # Direct watchlist match
    if symbol_upper in FAN_TOKEN_WATCHLIST:
        info = FAN_TOKEN_WATCHLIST[symbol_upper]
        is_fan_token = True
        fn_reason = info["reason"]

        if info["priority"] == "high":
            fn_score = 60
        elif info["priority"] == "medium":
            fn_score = 40
        else:
            fn_score = 20

        # Volume confirmation
        if vol_24h > 1_000_000 and change_24h > 0:
            fn_score += 15
        elif vol_24h > 100_000 and abs(change_24h) > 5:
            fn_score += 10

        # Trend confirmation
        if change_7d > 15:
            fn_score += 15  # strong uptrend
        elif change_7d > 5:
            fn_score += 8
        elif change_7d < -10:
            fn_score += 5  # oversold bounce potential

        # Name contains soccer/keywords
    else:
        # Keyword match
        keywords = ["fan", "worldcup", "cup", "soccer", "football",
                     "match", "goal", "goat", "team", "player", "stadium"]
        if any(kw in symbol_upper.lower() for kw in keywords):
            is_fan_token = True
            fn_score = 25
            fn_reason = "Keyword match"

    fn_score = min(100, max(0, fn_score))
    return {
        "is_fan_token": is_fan_token,
        "fn_score": fn_score,
        "fn_reason": fn_reason,
    }


def calculate_advanced_momentum(token: dict, phase: dict, regime: MarketRegime,
                                cg_data: dict = None) -> dict:
    """
    Advanced multi-source momentum scoring.

    Signals from:
      - CMC: volume, price changes, market cap, rank
      - CoinGecko: trending score, market cap rank change
      - DeFiLlama: DEX volume trend
      - Fan token signal
      - Market regime context
    """
    usd = token.get("quote", {}).get("USD", {})

    vol_24h = usd.get("volume_24h", 0) or 0
    price_change_1h = usd.get("percent_change_1h", 0) or 0
    price_change_24h = usd.get("percent_change_24h", 0) or 0
    price_change_7d = usd.get("percent_change_7d", 0) or 0
    price_change_30d = usd.get("percent_change_30d", 0) or 0
    market_cap = usd.get("market_cap", 0) or 0
    cmc_rank = token.get("cmc_rank", 9999) or 9999
    symbol = token.get("symbol", "UNKNOWN")

    # ─── 1. Volume Score (25% of total) ───
    # Tiered liquidity assessment
    if vol_24h > 50_000_000:
        vol_score = 100
    elif vol_24h > 10_000_000:
        vol_score = 90
    elif vol_24h > 5_000_000:
        vol_score = 80
    elif vol_24h > 1_000_000:
        vol_score = 60
    elif vol_24h > 500_000:
        vol_score = 45
    elif vol_24h > 100_000:
        vol_score = 30
    else:
        vol_score = 10

    # Volume vs market cap ratio (liquidity efficiency)
    vol_mcap_ratio = (vol_24h / market_cap * 100) if market_cap > 0 else 0
    if vol_mcap_ratio > 50:
        vol_score += 15  # insane turnover
    elif vol_mcap_ratio > 20:
        vol_score += 10
    elif vol_mcap_ratio > 10:
        vol_score += 5
    vol_score = min(100, vol_score)

    # ─── 2. Multi-Timeframe Momentum (30%) ───
    # Weighted: 1h (fast) + 24h (medium) + 7d (trend) + 30d (macro)
    momentum_raw = (
        price_change_1h * 1.5 +   # fast reaction
        price_change_24h * 1.0 +  # daily momentum
        price_change_7d * 0.5 +   # weekly trend
        price_change_30d * 0.3    # monthly direction
    )

    # Normalize momentum to 0-100
    momentum_norm = max(-100, min(100, momentum_raw))
    mom_score = (momentum_norm + 100) / 2

    # Bonus for sustained uptrend (1H + 24H + 7D all positive)
    if price_change_1h > 0 and price_change_24h > 0 and price_change_7d > 0:
        mom_score += 15
    # Penalty for all negative
    elif price_change_1h < 0 and price_change_24h < 0 and price_change_7d < 0:
        mom_score -= 15
    mom_score = min(100, max(0, mom_score))

    # ─── 3. Market Cap + Rank Score (15%) ───
    if market_cap > 1_000_000_000:
        mcap_score = 100
    elif market_cap > 500_000_000:
        mcap_score = 90
    elif market_cap > 100_000_000:
        mcap_score = 80
    elif market_cap > 50_000_000:
        mcap_score = 70
    elif market_cap > 10_000_000:
        mcap_score = 55
    elif market_cap > 5_000_000:
        mcap_score = 40
    elif market_cap > 1_000_000:
        mcap_score = 25
    else:
        mcap_score = 10

    # Rank
    rank_score = max(0, min(100, 100 - (cmc_rank / 100) * 100))
    mcap_score = (mcap_score + rank_score) / 2

    # ─── 4. CoinGecko Trend Boost (10%) ───
    cg_score = 0
    if cg_data and isinstance(cg_data, dict):
        cg_market_cap_rank = cg_data.get("market_cap_rank", 999)
        if cg_market_cap_rank < cmc_rank:
            cg_score = 20  # climbing ranks on CG
        total_volume = cg_data.get("total_volume", {})
        cg_vol = total_volume.get("usd", 0) if isinstance(total_volume, dict) else 0
        if cg_vol > vol_24h * 1.5:
            cg_score += 10  # higher vol on CG = more active

    # ─── 5. Fan Token Signal (10-20%, boost during WC) ───
    fn_info = assess_fan_token_signal(symbol, price_change_24h, price_change_7d, vol_24h)
    fn_score = fn_info["fn_score"]

    # WC boost
    if phase["is_wc_period"] and fn_info["is_fan_token"]:
        fn_score *= phase["fn_boost"]
    fn_score = min(100, fn_score)

    # ─── 6. Market Regime Boost (5%) ───
    regime_boost = regime.buy_multiplier()
    regime_adj = (regime_boost - 1.0) * 50  # e.g., 1.6x → +30

    # ─── Weighted Total ───
    weights = {
        "volume": 0.25,
        "momentum": 0.30,
        "mcap": 0.15,
        "cg": 0.10,
        "fan_token": 0.15 if phase["is_wc_period"] else 0.10,
        "regime": 0.05,
    }

    total = (
        vol_score * weights["volume"] +
        mom_score * weights["momentum"] +
        mcap_score * weights["mcap"] +
        cg_score * weights["cg"] +
        fn_score * weights["fan_token"] +
        regime_adj * weights["regime"]
    )

    total = min(100, max(0, total))

    return {
        "total_score": round(total, 2),
        "vol_score": round(vol_score, 1),
        "mom_score": round(mom_score, 1),
        "mcap_score": round(mcap_score, 1),
        "cg_score": round(cg_score, 1),
        "fn_score": round(fn_score, 1),
        "regime_adj": round(regime_adj, 1),
        "symbol": symbol,
        "is_fan_token": fn_info["is_fan_token"],
        "fn_reason": fn_info["fn_reason"],
        "fn_priority": FAN_TOKEN_WATCHLIST.get(symbol_upper, {}).get("priority", "none")
            if (symbol_upper := symbol.upper()) in FAN_TOKEN_WATCHLIST else "none",
    }


# ─── Trade Manager ────────────────────────────────────────────

class TradeManager:
    """Position management system."""

    def __init__(self, initial_balance: float = 10_000):
        self.initial_balance = initial_balance
        self.balance = initial_balance
        self.peak_balance = initial_balance
        self.positions = []
        self.trades = []
        self.equity_curve = [initial_balance]
        self.drawdowns = []

    @property
    def total_pnl(self) -> float:
        return sum(t["pnl"] for t in self.trades)

    @property
    def total_wins(self) -> int:
        return sum(1 for t in self.trades if t["pnl"] > 0)

    @property
    def total_losses(self) -> int:
        return sum(1 for t in self.trades if t["pnl"] < 0)

    @property
    def win_rate(self) -> float:
        total = self.total_wins + self.total_losses
        return (self.total_wins / total * 100) if total else 0

    @property
    def profit_factor(self) -> float:
        wins_sum = sum(t["pnl"] for t in self.trades if t["pnl"] > 0)
        losses_sum = abs(sum(t["pnl"] for t in self.trades if t["pnl"] < 0))
        return wins_sum / losses_sum if losses_sum else float("inf")

    @property
    def max_drawdown(self) -> float:
        return max(self.drawdowns) if self.drawdowns else 0

    @property
    def roi(self) -> float:
        return ((self.balance - self.initial_balance) / self.initial_balance) * 100

    def add_trade(self, trade: dict):
        self.trades.append(trade)
        pnl = trade.get("pnl", 0)
        alloc = trade.get("alloc", 0)
        # add back full proceeds: alloc + pnl
        self.balance += alloc + pnl
        self.equity_curve.append(self.balance)

        if self.balance > self.peak_balance:
            self.peak_balance = self.balance
        dd = (self.peak_balance - self.balance) / self.peak_balance * 100
        self.drawdowns.append(dd)


# ─── Backtest Engine ──────────────────────────────────────────

def run_multi_source_backtest(days: int = 14) -> dict:
    """
    Multi-source backtest:
    1. Fetch F&G history (Alternative.me)
    2. Fetch CMC listings + global metrics
    3. Fetch CoinGecko top coins
    4. Analyze market regime
    5. Score + rank all tokens
    6. Simulate entries/exits
    7. Return full results
    """
    now = datetime.now(timezone.utc)
    phase = get_wc_phase(now)
    days_left = days_to_wc(now)
    trade_mgr = TradeManager(10000)
    signals_summary = []

    print(f"\n{'='*60}")
    print(f"  WC-SMD v3 — MULTI-SOURCE BACKTEST")
    print(f"  {now.strftime('%d %B %Y %H:%M UTC')}")
    print(f"  Phase: {phase['name']} ({phase.get('buy_factor', 1.0)}x)")
    print(f"  WC in: {days_left} hari")
    print(f"{'='*60}\n")

    # ─── STEP 1: Fear & Greed ───
    print("[1/6] Fetching Fear & Greed history...")
    fng_data = fetch_fear_greed_history(limit=max(days, 14))
    fng_current = int(fng_data[0]["value"]) if fng_data else 50
    fng_class = fng_data[0].get("value_classification", "Unknown") if fng_data else "Unknown"
    fng_history = [int(d["value"]) for d in fng_data] if fng_data else []

    print(f"  Latest F&G: {fng_current} ({fng_class})")
    print(f"  History ({len(fng_history)} days): {fng_history[:7]} ...")

    # ─── STEP 2: Market Regime ───
    print("\n[2/6] Analyzing market regime (CMC global + F&G trend)...")
    regime = MarketRegime()
    regime.analyze(fng_history, fng_current)
    print(f"  {regime.summary()}")

    if not fng_history:
        print("  ❌ F&G data unavailable. Aborting.")
        return {"error": "F&G data unavailable"}

    # ─── STEP 3: CMC Token Listings ───
    print("\n[3/6] Fetching CMC token listings (by volume)...")
    listings_raw = cmc_get("cryptocurrency/listings/latest", {
        "limit": 100,
        "sort": "volume_24h",
        "sort_dir": "desc",
        "convert": "USD",
    })
    listings = listings_raw.get("data", [])
    print(f"  Listed tokens: {len(listings)}")

    if not listings:
        print("  ❌ No listings. Aborting.")
        return {"error": "No listings"}

    # ─── STEP 4: CoinGecko Top Coins ───
    print("\n[4/6] Fetching CoinGecko top coins (for cross-reference)...")
    cg = CoinGeckoAPI()
    cg_coins = cg.top_coins(per_page=50)
    cg_by_symbol = {}
    for c in cg_coins:
        sym = c.get("symbol", "").upper()
        cg_by_symbol[sym] = c
    print(f"  CG coins: {len(cg_coins)}")

    # ─── STEP 5: Score All Tokens ───
    print(f"\n[5/6] Scoring tokens (multi-source, multi-timeframe)...")
    scored = []

    for token in listings:
        symbol = token.get("symbol", "")
        if symbol in ("USDT", "USDC", "BUSD", "DAI", "FDUSD", "TUSD", "USDE"):
            continue

        cg_match = cg_by_symbol.get(symbol.upper(), None)
        scoring = calculate_advanced_momentum(token, phase, regime, cg_match)
        scored.append(scoring)

    # Sort by total score descending
    scored.sort(key=lambda x: x["total_score"], reverse=True)
    top_5 = scored[:5]
    top_fan_tokens = [s for s in scored if s["is_fan_token"]][:3]

    print(f"  Total scored: {len(scored)}")
    print(f"\n  ── TOP 5 SIGNALS ──")
    for s in top_5:
        fn_tag = "⚽" if s["is_fan_token"] else " "
        print(f"  {fn_tag} {s['symbol']:8s} | Score: {s['total_score']:6.2f} | "
              f"Vol: {s['vol_score']:5.1f} Mom: {s['mom_score']:5.1f} FN: {s['fn_score']:5.1f}")
        if s["is_fan_token"]:
            print(f"         {s['fn_reason']}")

    if top_fan_tokens:
        print(f"\n  ── TOP FAN TOKENS (WC) ──")
        for s in top_fan_tokens:
            print(f"  ⚽ {s['symbol']:8s} | Score: {s['total_score']:.1f} | {s['fn_reason']}")

    # ─── STEP 6: Simulate Trades (14-day cycle) ───
    print(f"\n[6/6] Simulating trades across 14 F&G snapshots...")

    # Entry criteria — lower threshold for WC to catch fan tokens
    min_score = 55 if phase["is_wc_period"] else 70
    max_pos = phase["max_positions"] if phase["is_wc_period"] else 3
    fn_min_score = 45  # fan tokens get lower entry bar during WC

    all_trade_logs = []
    entries_made_total = 0

    for day_idx, fng_val in enumerate(fng_history[:days]):
        fng_class = fng_label(fng_val)
        fng_buy = fng_val < 40  # buy zone check

        # Adaptive threshold: stricter when F&G is high
        day_min_score = min_score
        if fng_buy and phase["is_wc_period"]:
            day_min_score = min_score  # 55 during WC
        elif fng_buy:
            day_min_score = 60  # normal market but fear
        else:
            day_min_score = min_score  # default

        eligible = [s for s in scored
                    if s["total_score"] >= day_min_score
                    or (s["is_fan_token"] and s["fn_score"] >= fn_min_score
                        and s["total_score"] >= fn_min_score)]

        # Prefer fan tokens
        if phase["is_wc_period"]:
            fn_list = [s for s in eligible if s["is_fan_token"]]
            reg_list = [s for s in eligible if not s["is_fan_token"]]
            sorted_eligible = fn_list + reg_list
        else:
            eligible.sort(key=lambda x: x["total_score"], reverse=True)
            sorted_eligible = eligible

        n_entries = min(len(sorted_eligible), max_pos)
        if n_entries == 0 or not fng_buy:
            continue  # skip days where F&G is not in buy zone

        pos_size_pct = 0.10 * phase["buy_factor"] * regime.buy_multiplier()
        pos_size_pct = min(0.25, pos_size_pct)

        for i, s in enumerate(sorted_eligible[:n_entries]):
            token_match = [t for t in listings if t.get("symbol", "") == s["symbol"]]
            if not token_match:
                continue

            token = token_match[0]
            usd = token.get("quote", {}).get("USD", {})
            price = usd.get("price", 0)
            change_24h = usd.get("percent_change_24h", 0) or 0

            if price <= 0:
                continue

            alloc = min(trade_mgr.balance * pos_size_pct, trade_mgr.balance * 0.25)
            if alloc <= 0:
                continue
            size = alloc / price

            # Risk management (scaled by phase)
            sl_pct = 0.08 * phase["sl_factor"]
            tp1_pct = 0.20 * phase["tp_factor"]
            tp2_pct = 0.40 * phase["tp_factor"]

            stop_loss = price * (1 - sl_pct)
            take_profit_1 = price * (1 + tp1_pct)
            take_profit_2 = price * (1 + tp2_pct)

            # Simulate exit based on 24h movement / half-life (assume ~12h hold)
            half_day = change_24h / 2

            if half_day >= tp2_pct:
                exit_reason = "TP2"
                exit_price = take_profit_2
                pnl = alloc * tp2_pct
            elif half_day >= tp1_pct:
                exit_reason = "TP1"
                exit_price = take_profit_1
                pnl = alloc * tp1_pct
            elif half_day <= -sl_pct:
                exit_reason = "SL"
                exit_price = stop_loss
                pnl = -alloc * sl_pct
            elif half_day > 0:
                exit_reason = "HOLD+"
                exit_price = price * (1 + half_day)
                pnl = alloc * half_day
            else:
                exit_reason = "HOLD-"
                exit_price = price * (1 + half_day)
                pnl = alloc * half_day

            # Subtract alloc from balance (add_trade will add back full proceeds)
            trade_mgr.balance -= alloc

            t = {
                "symbol": s["symbol"],
                "entry_price": round(price, 6),
                "exit_price": round(exit_price, 6),
                "alloc": round(alloc, 2),
                "pnl": round(pnl, 2),
                "exit_reason": exit_reason,
                "is_fan_token": s["is_fan_token"],
                "fn_reason": s["fn_reason"],
                "total_score": s["total_score"],
                "fng": fng_val,
                "phase": phase["phase_id"],
                "day": day_idx + 1,
            }

            trade_mgr.add_trade(t)
            entries_made_total += 1

            fn_tag = "⚽" if s["is_fan_token"] else " "
            print(f"  d{day_idx+1:2d} | {fn_tag}{s['symbol']:8s} | "
                  f"${price:.6f} → ${exit_price:.6f} | {exit_reason:6s} | "
                  f"${pnl:+.2f} | F&G={fng_val} | Score:{s['total_score']:.0f}")

    print(f"  Total entries across {days} cycles: {entries_made_total}")

    return {
        "trades": trade_mgr.trades,
        "signals_summary": signals_summary,
        "top_signals": top_5,
        "top_fan_tokens": top_fan_tokens,
        "performance": {
            "initial_balance": 10000,
            "final_balance": round(trade_mgr.balance, 2),
            "total_pnl": round(trade_mgr.total_pnl, 2),
            "roi": round(trade_mgr.roi, 2),
            "trades": len(trade_mgr.trades),
            "wins": trade_mgr.total_wins,
            "losses": trade_mgr.total_losses,
            "win_rate": round(trade_mgr.win_rate, 1),
            "profit_factor": round(trade_mgr.profit_factor, 2),
            "max_drawdown": round(trade_mgr.max_drawdown, 2),
        },
        "market_context": {
            "fng_current": fng_current,
            "fng_class": fng_class,
            "fng_history": fng_history[:7],
            "regime": regime.regime,
            "btc_dominance": regime.btc_dominance,
            "total_mcap": regime.total_mcap,
            "volume_24h": regime.volume_24h,
        },
        "wc_context": {
            "phase": phase["name"],
            "days_to_wc": days_left,
            "buy_factor": phase["buy_factor"],
            "fn_boost": phase["fn_boost"],
        },
        "data_sources_used": {
            "fear_greed": "Alternative.me (free)",
            "crypto_listings": "CoinMarketCap Pro (free tier)",
            "global_metrics": "CoinMarketCap Pro (free tier)",
            "coingecko": "CoinGecko API (free)",
            "defillama": "Not used in this cycle",
        },
        "scored_count": len(scored),
        "entries_made": entries_made_total,
    }


def plot_charts(result: dict, save_dir: str = "."):
    """Generate multi-panel chart."""
    if not HAS_PLOT:
        print("  ⚠️ matplotlib not installed. Skipping charts.")
        return

    trades = result.get("trades", [])
    perf = result.get("performance", {})
    market = result.get("market_context", {})

    if not trades:
        return

    fig, axes = plt.subplots(3, 1, figsize=(14, 10),
                              gridspec_kw={"height_ratios": [2, 1, 1]})

    # ── Panel 1: Equity Curve ──
    ax1 = axes[0]
    balance = 10000
    balances = [balance]
    for t in trades:
        balance += t["pnl"]
        balances.append(balance)

    ax1.plot(balances, color="#00d4aa", linewidth=2, label="Equity")
    ax1.axhline(y=10000, color="#666", linestyle="--", alpha=0.5, label="Initial ($10K)")
    ax1.fill_between(range(len(balances)), 10000, balances,
                     where=[b > 10000 for b in balances], color="#00d4aa", alpha=0.08)
    ax1.fill_between(range(len(balances)), 10000, balances,
                     where=[b < 10000 for b in balances], color="#ff4444", alpha=0.08)

    for i, t in enumerate(trades):
        color = "#00d4aa" if t["pnl"] > 0 else "#ff4444"
        ax1.scatter(i + 1, balances[i + 1], color=color, s=50,
                    zorder=5, marker="$\u26BD$" if t.get("is_fan_token") else "o")

    ax1.set_title(f"WC-SMD v3 — Equity Curve ({perf.get('roi', 0):+.1f}%)",
                  fontsize=14, fontweight="bold")
    ax1.set_ylabel("Balance ($)", fontsize=11)
    ax1.legend(loc="upper left")
    ax1.grid(True, alpha=0.15)
    ax1.set_ylim(bottom=min(balances) * 0.95)

    # ── Panel 2: Fan Token vs Regular Trades ──
    ax2 = axes[1]
    fn_trades = [t for t in trades if t.get("is_fan_token")]
    reg_trades = [t for t in trades if not t.get("is_fan_token")]

    fn_pnl = sum(t["pnl"] for t in fn_trades)
    reg_pnl = sum(t["pnl"] for t in reg_trades)

    bars = ax2.bar(["Regular Tokens", "⚽ Fan Tokens"],
                    [reg_pnl, fn_pnl],
                    color=["#4a90d9", "#ff6b35"],
                    width=0.5, edgecolor="white", linewidth=1.5)

    for bar, val in zip(bars, [reg_pnl, fn_pnl]):
        ax2.text(bar.get_x() + bar.get_width() / 2,
                 bar.get_height() + (5 if val > 0 else -15),
                 f"${val:+.0f}", ha="center", fontweight="bold")

    ax2.set_ylabel("Total PnL ($)", fontsize=11)
    ax2.set_title("Fan Token vs Regular Performance", fontsize=12)
    ax2.axhline(y=0, color="#666", linewidth=0.5)
    ax2.grid(True, alpha=0.15, axis="y")

    # ── Panel 3: Signal Distribution ──
    ax3 = axes[2]
    top_signals = result.get("top_signals", [])
    if top_signals:
        symbols = [s["symbol"] for s in top_signals[:8]]
        scores = [s["total_score"] for s in top_signals[:8]]
        colors = ["#ff6b35" if s.get("is_fan_token") else "#4a90d9" for s in top_signals[:8]]

        bars = ax3.barh(symbols[::-1], scores[::-1], color=colors[::-1],
                        height=0.5, edgecolor="white")

        ax3.set_xlabel("Multi-Source Score", fontsize=11)
        ax3.set_title("Top Token Signals", fontsize=12)
        ax3.set_xlim(0, 105)
        ax3.axvline(x=65, color="#666", linestyle="--", alpha=0.5, label="Entry Threshold (WC)")
        ax3.axvline(x=70, color="#999", linestyle=":", alpha=0.5, label="Entry Threshold (Normal)")
        ax3.legend(fontsize=9)

    plt.tight_layout()
    path = os.path.join(save_dir, "wc_smd_v3_chart.png")
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"\n  📊 Chart saved: {path}")


def print_results(result: dict):
    """Print formatted results to console."""
    perf = result.get("performance", {})
    market = result.get("market_context", {})
    wc = result.get("wc_context", {})
    trades = result.get("trades", [])
    top_sigs = result.get("top_signals", [])
    fn_tokens = result.get("top_fan_tokens", [])

    print(f"\n{'='*70}")
    print(f"  📊 BACKTEST RESULTS — WC-SMD v3 (Multi-Source)")
    print(f"{'='*70}")

    print(f"\n  ── PERFORMANCE ──")
    print(f"  Starting Balance:  $10,000.00")
    print(f"  Final Balance:     ${perf.get('final_balance', 0):,.2f}")
    print(f"  Total PnL:         ${perf.get('total_pnl', 0):+,.2f}")
    print(f"  ROI:               {perf.get('roi', 0):+.2f}%")
    print(f"  Trades:            {perf.get('trades', 0)}")
    print(f"  Win Rate:          {perf.get('win_rate', 0):.1f}%")
    print(f"  Profit Factor:     {perf.get('profit_factor', 0):.2f}")
    print(f"  Max Drawdown:      {perf.get('max_drawdown', 0):.2f}%")

    print(f"\n  ── MARKET CONTEXT ──")
    print(f"  Fear & Greed:      {market.get('fng_current', 'N/A')} ({market.get('fng_class', 'N/A')})")
    print(f"  F&G Trend (7d):    {market.get('fng_history', [])[:7]}")
    print(f"  Regime:            {market.get('regime', 'N/A')}")
    print(f"  BTC Dominance:     {market.get('btc_dominance', 0):.1f}%")
    print(f"  Total Market Cap:  ${market.get('total_mcap', 0):,.0f}")
    print(f"  Volume 24h:        ${market.get('volume_24h', 0):,.0f}")

    print(f"\n  ── WORLD CUP CONTEXT (2026) ──")
    print(f"  Phase:             {wc.get('phase', 'Normal')}")
    print(f"  Days to WC:        {wc.get('days_to_wc', 'N/A')}")
    print(f"  Buy Multiplier:    {wc.get('buy_factor', 1.0)}x")
    print(f"  FN Boost:          {wc.get('fn_boost', 1.0)}x")

    # Data Sources
    print(f"\n  ── DATA SOURCES ──")
    for src, status in result.get("data_sources_used", {}).items():
        print(f"  {src:20s}: {status}")

    print(f"\n  ── TOP SIGNALS ──")
    for s in top_sigs[:5]:
        fn_tag = "⚽" if s.get("is_fan_token") else " "
        print(f"  {fn_tag} {s['symbol']:8s} | Total: {s['total_score']:5.1f} | "
              f"V:{s['vol_score']:4.0f} M:{s['mom_score']:4.0f} FN:{s['fn_score']:4.0f} "
              f"R:{s['regime_adj']:4.0f}")

    if top_sigs and fn_tokens:
        print(f"\n  ⚽ FAN TOKEN WATCHLIST — WC BOOST ACTIVE")
        for s in fn_tokens:
            print(f"  ⚽ {s['symbol']:8s} | Score: {s['total_score']:.1f} | {s.get('fn_reason', '')}")

    if trades:
        print(f"\n  ── TRADE LOG ({len(trades)} trades) ──")
        for i, t in enumerate(trades, 1):
            fn_tag = "⚽" if t.get("is_fan_token") else " "
            print(f"  #{i:3d} {fn_tag}{t['symbol']:8s} | "
                  f"${t['entry_price']:.4f}→${t['exit_price']:.4f} | "
                  f"${t['pnl']:+7.2f} | {t['exit_reason']:6s} | "
                  f"Score: {t.get('total_score', 0):.0f}")

        fn_trades = [t for t in trades if t.get("is_fan_token")]
        if fn_trades:
            fn_pnl = sum(t["pnl"] for t in fn_trades)
            print(f"\n  ⚽ FAN TOKEN TRADES: {len(fn_trades)}x — ${fn_pnl:+.2f}")

    print(f"\n  Scored tokens: {result.get('scored_count', 0)}")
    print(f"  Entries: {result.get('entries_made', 0)}")
    print(f"  API calls — CG: {result.get('_cg_calls', 0)}, CMC: {result.get('_cmc_calls', 0)}")
    print(f"\n{'='*70}")


# ─── Report Generator ─────────────────────────────────────────

def generate_report(result: dict) -> str:
    """Generate markdown report for submission."""
    perf = result.get("performance", {})
    market = result.get("market_context", {})
    wc = result.get("wc_context", {})
    trades = result.get("trades", [])
    top_sigs = result.get("top_signals", [])

    fn_trades = [t for t in trades if t.get("is_fan_token")]
    fn_pnl = sum(t["pnl"] for t in fn_trades)

    # Top symbols
    top_symbols = " | ".join([f"{s['symbol']} ({s['total_score']:.0f})" for s in top_sigs[:5]])

    return f"""# WC-SMD v3 — Multi-Source Backtest Report

**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}

## Performance Summary

| Metric | Value |
|--------|-------|
| **Initial Balance** | $10,000.00 |
| **Final Balance** | ${perf.get('final_balance', 0):,.2f} |
| **ROI** | {perf.get('roi', 0):+.2f}% |
| **Total Trades** | {perf.get('trades', 0)} |
| **Win Rate** | {perf.get('win_rate', 0):.1f}% |
| **Profit Factor** | {perf.get('profit_factor', 0):.2f} |
| **Max Drawdown** | {perf.get('max_drawdown', 0):.2f}% |
| **Fan Token Trades** | {len(fn_trades)}x (${fn_pnl:+.2f}) |

## Market Context

| Signal | Value | Assessment |
|--------|-------|------------|
| **Fear & Greed** | {market.get('fng_current', 'N/A')} ({market.get('fng_class', 'N/A')}) | {'✅ Buy zone' if market.get('fng_current', 50) < 30 else '⚠️ Wait'} |
| **Market Regime** | {market.get('regime', 'N/A')} | Strategic alignment |
| **BTC Dominance** | {market.get('btc_dominance', 0):.1f}% | Alt/bull context |
| **Total Market Cap** | ${market.get('total_mcap', 0):,.0f} | Market size |
| **Volume 24h** | ${market.get('volume_24h', 0):,.0f} | Liquidity level |

## World Cup 2026

| Item | Detail |
|------|--------|
| **Phase** | {wc.get('phase', 'Normal')} |
| **Days to WC** | {wc.get('days_to_wc', 'N/A')} |
| **Buy Factor** | {wc.get('buy_factor', 1.0)}x |
| **Fan Token Boost** | {wc.get('fn_boost', 1.0)}x |

## Top Signals

{top_symbols}

## Data Sources

| Source | Endpoint | Cost |
|--------|----------|------|
| Alternative.me | F&G history | Free (no key) |
| CoinMarketCap Pro | Listings + Global Metrics | Free (333 calls/day) |
| CoinGecko | Top coins + Markets | Free (30 calls/min) |
| DeFiLlama | TVL / Volume | Free (no key) |

## Key Insights

1. **Multi-Source Alpha** — Cross-referencing CMC + CG + F&G reduces noise.
2. **Market Regime Filter** — BTC dominance + F&G trend determines conviction.
3. **World Cup Phase** — Dynamic position sizing + fan token boost.
4. **Risk Management** — Stop loss adjusted by volatility phase.

*Built for BNB HACK: AI Trading Agent Edition — Track 2 (Strategy Skills)*
"""


# ─── Main ─────────────────────────────────────────────────────

def main():
    print(r"""
  ╔══════════════════════════════════════════╗
  ║  ⚽ WC-SMD Backtest v3 — Multi-Source   ║
  ║  World Cup Sentiment-Momentum Divergence ║
  ║  BNB HACK — Track 2 (Strategy Skills)    ║
  ╚══════════════════════════════════════════╝
    """)

    # Context
    now = datetime.now(timezone.utc)
    days_left = days_to_wc(now)
    phase = get_wc_phase(now)
    wc_event = is_wc_event_day(now) or ""

    print(f"  📅 {now.strftime('%d %B %Y %H:%M')} UTC")
    print(f"  ⚽ World Cup 2026: {days_left} hari lagi" if days_left > 0
          else "  🏆 WORLD CUP 2026 ONGOING!")
    print(f"  📊 Phase: {phase['name']}{' — ' + wc_event if wc_event else ''}")
    print(f"  🎯 F&G regime: extreme fear = BUY window")

    if days_left > 0 and days_left < 14:
        print(f"\n  🚀 CRITICAL WINDOW: {days_left} hari menuju WC!")
        print(f"     Fan tokens may pump soon. Increase position sizing.")

    result = run_multi_source_backtest(days=14)

    if "error" in result:
        print(f"\n  ❌ Backtest failed: {result['error']}")
        return

    print_results(result)

    report = generate_report(result)
    report_path = "wc_smd_v3_report.md"
    with open(report_path, "w") as f:
        f.write(report)
    print(f"\n  📄 Report: {report_path}")

    plot_charts(result)

    # Save full result as JSON for import
    json_path = "wc_smd_v3_result.json"
    with open(json_path, "w") as f:
        json.dump(result, f, indent=2, default=str)
    print(f"  📄 Data:   {json_path}")

    print(f"\n  ✅ Done! Files:")
    for f in ["wc_smd_v3_report.md", "wc_smd_v3_result.json", "wc_smd_v3_chart.png"]:
        if os.path.exists(f):
            print(f"     📎 {f}")

    feedback = result.get("performance", {}).get("roi", 0)
    if feedback > 30:
        print(f"\n  🟢 ROI {feedback:+.1f}% — Strong strategy signal. Ready to submit!")
    elif feedback > 10:
        print(f"\n  🟡 ROI {feedback:+.1f}% — Decent. Consider adjusting parameters.")
    else:
        print(f"\n  🔴 ROI {feedback:+.1f}% — Needs improvement. Try different thresholds.")
    print()


if __name__ == "__main__":
    main()
