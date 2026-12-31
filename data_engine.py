"""
data_engine.py
Production PSX Data Engine with Strict Data Integrity & Multi-Source Fallback.
Zero synthetic fabrication in production.
"""

from __future__ import annotations
import os
import json
import math
import datetime
import requests
import pandas as pd

CACHE_DIR = os.environ.get("PSX_CACHE_DIR") or os.path.join(os.path.dirname(__file__), ".cache")
os.makedirs(CACHE_DIR, exist_ok=True)

# Top 75 Most Liquid & Active PSX Stocks across All Core Sectors
PSX_WATCHLIST = {
    # --- Oil & Gas Exploration (E&P) ---
    "OGDC": {"name": "Oil & Gas Development Company Limited", "sector": "Oil & Gas Exploration"},
    "PPL": {"name": "Pakistan Petroleum Limited", "sector": "Oil & Gas Exploration"},
    "MARI": {"name": "Mari Petroleum Company Limited", "sector": "Oil & Gas Exploration"},
    "POL": {"name": "Pakistan Oilfields Limited", "sector": "Oil & Gas Exploration"},

    # --- Commercial & Islamic Banks ---
    "MEBL": {"name": "Meezan Bank Limited", "sector": "Islamic Commercial Banks"},
    "MCB": {"name": "MCB Bank Limited", "sector": "Commercial Banks"},
    "UBL": {"name": "United Bank Limited", "sector": "Commercial Banks"},
    "HBL": {"name": "Habib Bank Limited", "sector": "Commercial Banks"},
    "BAFL": {"name": "Bank Alfalah Limited", "sector": "Commercial Banks"},
    "BAHL": {"name": "Bank AL Habib Limited", "sector": "Commercial Banks"},
    "FABL": {"name": "Faysal Bank Limited", "sector": "Islamic Commercial Banks"},
    "BIPL": {"name": "BankIslami Pakistan Limited", "sector": "Islamic Commercial Banks"},
    "AKBL": {"name": "Askari Bank Limited", "sector": "Commercial Banks"},
    "NBP": {"name": "National Bank of Pakistan", "sector": "Commercial Banks"},

    # --- Fertilizer ---
    "FFC": {"name": "Fauji Fertilizer Company Limited", "sector": "Fertilizer"},
    "EFERT": {"name": "Engro Fertilizers Limited", "sector": "Fertilizer"},
    "ENGROH": {"name": "Engro Holdings Limited (formerly Engro Corporation)", "sector": "Fertilizer / Conglomerate"},
    "FATIMA": {"name": "Fatima Fertilizer Company Limited", "sector": "Fertilizer"},

    # --- Cement ---
    "LUCK": {"name": "Lucky Cement Limited", "sector": "Cement"},
    "DGKC": {"name": "D.G. Khan Cement Company", "sector": "Cement"},
    "MLCF": {"name": "Maple Leaf Cement Factory", "sector": "Cement"},
    "PIOC": {"name": "Pioneer Cement Limited", "sector": "Cement"},
    "CHCC": {"name": "Cherat Cement Company Limited", "sector": "Cement"},
    "FCCL": {"name": "Fauji Cement Company Limited", "sector": "Cement"},
    "KOHC": {"name": "Kohat Cement Company Limited", "sector": "Cement"},
    "POWER": {"name": "Power Cement Limited", "sector": "Cement"},

    # --- Technology & Telecommunication ---
    "SYS": {"name": "Systems Limited", "sector": "Technology"},
    "TRG": {"name": "TRG Pakistan Limited", "sector": "Technology"},
    "AVN": {"name": "Avanceon Limited", "sector": "Technology"},
    "AIRLINK": {"name": "Air Link Communication Limited", "sector": "Technology"},
    "PTC": {"name": "Pakistan Telecommunication Company", "sector": "Telecommunication"},
    "NETSOL": {"name": "NetSol Technologies Limited", "sector": "Technology"},
    "OCTOPUS": {"name": "Octopus Digital Limited", "sector": "Technology"},
    "WTL": {"name": "WorldCall Telecom Limited", "sector": "Telecommunication"},

    # --- Power Generation & Distribution ---
    "HUBC": {"name": "The Hub Power Company Limited", "sector": "Power Generation"},
    "KAPCO": {"name": "Kot Addu Power Company Limited", "sector": "Power Generation"},
    "KEL": {"name": "K-Electric Limited", "sector": "Power Distribution"},
    "NCPL": {"name": "Nishat Chunian Power Limited", "sector": "Power Generation"},
    "NPL": {"name": "Nishat Power Limited", "sector": "Power Generation"},

    # --- Oil & Gas Marketing (OMCs) & Distribution ---
    "PSO": {"name": "Pakistan State Oil Company", "sector": "Oil & Gas Marketing"},
    "APL": {"name": "Attock Petroleum Limited", "sector": "Oil & Gas Marketing"},
    "SNGP": {"name": "Sui Northern Gas Pipelines Limited", "sector": "Gas Distribution"},
    "SSGC": {"name": "Sui Southern Gas Company Limited", "sector": "Gas Distribution"},
    "HASCOL": {"name": "Hascol Petroleum Limited", "sector": "Oil & Gas Marketing"},

    # --- Refineries ---
    "ATRL": {"name": "Attock Refinery Limited", "sector": "Refinery"},
    "PRL": {"name": "Pakistan Refinery Limited", "sector": "Refinery"},
    "NRL": {"name": "National Refinery Limited", "sector": "Refinery"},
    "CNERGY": {"name": "Cnergyico PK Limited (formerly Cynergico/Byco)", "sector": "Refinery"},

    # --- Pharmaceuticals & Chemicals ---
    "SEARL": {"name": "The Searle Company Limited", "sector": "Pharmaceuticals"},
    "AGP": {"name": "AGP Limited", "sector": "Pharmaceuticals"},
    "CPHL": {"name": "Citi Pharma Limited", "sector": "Pharmaceuticals"},
    "GLAXO": {"name": "GlaxoSmithKline Pakistan", "sector": "Pharmaceuticals"},
    "HINOON": {"name": "Highnoon Laboratories Limited", "sector": "Pharmaceuticals"},
    "LOTCHEM": {"name": "Lotte Chemical Pakistan Limited", "sector": "Chemicals"},
    "EPCL": {"name": "Engro Polymer & Chemicals Limited", "sector": "Chemicals"},
    "GGL": {"name": "Ghani Global Holdings Limited (formerly Ghani Global)", "sector": "Chemicals"},

    # --- Automobile & Engineering ---
    "MTL": {"name": "Millat Tractors Limited", "sector": "Automobile Assembler"},
    "INDU": {"name": "Indus Motor Company Limited", "sector": "Automobile Assembler"},
    "SAZEW": {"name": "Sazgar Engineering Works", "sector": "Automobile Assembler"},
    "AGTL": {"name": "Al-Ghazi Tractors Limited", "sector": "Automobile Assembler"},
    "THALL": {"name": "Thal Limited", "sector": "Automobile Parts"},
    "MUGHAL": {"name": "Mughal Iron & Steel Industries", "sector": "Engineering / Steel"},
    "ISL": {"name": "International Steels Limited", "sector": "Engineering / Steel"},
    "INIL": {"name": "International Industries Limited", "sector": "Engineering / Steel"},
    "TGL": {"name": "Tariq Glass Industries Limited", "sector": "Glass & Ceramics"},

    # --- Textile, Packaging & Consumer Foods ---
    "NML": {"name": "Nishat Mills Limited", "sector": "Textile Composite"},
    "ILP": {"name": "Interloop Limited", "sector": "Textile Composite"},
    "KTML": {"name": "Kohinoor Textile Mills Limited", "sector": "Textile Composite"},
    "GATM": {"name": "Gul Ahmed Textile Mills Limited", "sector": "Textile Composite"},
    "IPAK": {"name": "International Packaging Films Limited", "sector": "Packaging"},
    "UNITY": {"name": "Unity Foods Limited", "sector": "Food & Personal Care"},
    "FCEPL": {"name": "FrieslandCampina Engro Pakistan", "sector": "Food & Personal Care"},
    "NATF": {"name": "National Foods Limited", "sector": "Food & Personal Care"},
}


def audit_watchlist(live_symbols) -> dict:
    """
    Compares the tracked watchlist against a live PSX symbol list.

    Tickers get renamed (ENGRO -> ENGROH) and delisted (FFBL, SHEL), which would
    otherwise leave the screener querying symbols that can never return data.
    Derivative suffixes such as -OCT/-NOV (futures) are ignored.
    """
    base = {str(s).strip().upper().split("-")[0] for s in (live_symbols or []) if str(s).strip()}
    missing = sorted(sym for sym in PSX_WATCHLIST if sym not in base)
    return {
        "total": len(PSX_WATCHLIST),
        "live": len(PSX_WATCHLIST) - len(missing),
        "missing": missing,
    }


def get_watchlist() -> dict:
    return PSX_WATCHLIST


def get_symbol_sector(symbol: str) -> str:
    clean = symbol.upper().replace(".KA", "").replace(".PSX", "")
    info = PSX_WATCHLIST.get(clean, {})
    return info.get("sector", "Other")


def get_symbol_name(symbol: str) -> str:
    clean = symbol.upper().replace(".KA", "").replace(".PSX", "")
    info = PSX_WATCHLIST.get(clean, {})
    return info.get("name", clean)


def _fetch_from_yahoo(clean_symbol: str, period: str = "6mo") -> pd.DataFrame:
    """
    Fetches real market data from Yahoo Finance via .KA suffix.
    Uses auto_adjust=False to preserve raw unadjusted spot prices matching broker terminals (KATS),
    preventing dividend/split back-adjustments from distorting price levels.
    """
    import yfinance as yf
    ticker_str = f"{clean_symbol}.KA"
    ticker = yf.Ticker(ticker_str)
    df = ticker.history(period=period, interval="1d", auto_adjust=False)
    if df is not None and not df.empty and len(df) >= 20:
        df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
        df.index = pd.to_datetime(df.index).tz_localize(None)
        return df
    return None


def check_has_true_ohlc(df: pd.DataFrame) -> bool:
    """
    Deterministically verifies whether a dataframe contains true intraday
    excursions (wicks) beyond the Open and Close prices.
    If High == max(Open, Close) and Low == min(Open, Close) across all bars,
    the data is synthetic or approximated without true intraday range.
    """
    if df is None or df.empty or len(df) < 5:
        return False
    for col in ["Open", "High", "Low", "Close"]:
        if col not in df.columns:
            return False

    max_oc = df[["Open", "Close"]].max(axis=1)
    min_oc = df[["Open", "Close"]].min(axis=1)

    has_high_wicks = (df["High"] > max_oc + 1e-5).any()
    has_low_wicks = (df["Low"] < min_oc - 1e-5).any()

    return bool(has_high_wicks or has_low_wicks)


# Pakistan Standard Time (PKT = UTC+5) for deterministic date conversion on all servers
PKT_TZ = datetime.timezone(datetime.timedelta(hours=5))


def get_expected_session_date(as_of: datetime.datetime | None = None) -> datetime.date:
    """
    Returns the most recent completed/expected trading session date for the PSX.
    Uses Pakistan Standard Time (PKT = UTC+5).

    PSX Trading Hours (PKT):
      - Monday - Thursday: 09:15 - 15:30 (Closing auction ends by 16:15 PKT)
      - Friday: 09:00 - 12:00, 14:30 - 16:30 (Closing auction ends by 17:00 PKT)
      - Saturday & Sunday: Closed

    Rules:
      - Saturday or Sunday: Preceding Friday is the expected completed session.
      - Monday:
          - After 16:15 PKT: Today (Monday) is the expected completed session.
          - Before 16:15 PKT: Previous Friday (3 days prior) is the latest completed session.
      - Tuesday - Thursday:
          - After 16:15 PKT: Today is the expected completed session.
          - Before 16:15 PKT: Yesterday (1 day prior) is the latest completed session.
      - Friday:
          - After 17:00 PKT: Today (Friday) is the expected completed session.
          - Before 17:00 PKT: Thursday (1 day prior) is the latest completed session.
    """
    if as_of is None:
        now_pkt = datetime.datetime.now(PKT_TZ)
    else:
        if as_of.tzinfo is None:
            now_pkt = as_of.replace(tzinfo=PKT_TZ)
        else:
            now_pkt = as_of.astimezone(PKT_TZ)

    weekday = now_pkt.weekday()  # 0: Mon, 1: Tue, 2: Wed, 3: Thu, 4: Fri, 5: Sat, 6: Sun
    hour = now_pkt.hour
    minute = now_pkt.minute
    time_float = hour + minute / 60.0

    # Market close cutoff in PKT
    cutoff = 17.0 if weekday == 4 else 16.25

    if weekday == 5:  # Saturday -> Friday
        return (now_pkt - datetime.timedelta(days=1)).date()
    elif weekday == 6:  # Sunday -> Friday
        return (now_pkt - datetime.timedelta(days=2)).date()
    elif weekday == 0:  # Monday
        if time_float >= cutoff:
            return now_pkt.date()
        else:
            return (now_pkt - datetime.timedelta(days=3)).date()
    else:  # Tuesday - Friday
        if time_float >= cutoff:
            return now_pkt.date()
        else:
            return (now_pkt - datetime.timedelta(days=1)).date()


def is_session_settled(
    latest_candle_date: datetime.date | datetime.datetime | str,
    as_of: datetime.datetime | None = None,
) -> tuple[bool, datetime.date, str]:
    """
    Evaluates whether the provided candle date represents the expected completed PSX session.
    Returns:
        (is_settled, expected_date, explanation)
    """
    if isinstance(latest_candle_date, str):
        candle_date = datetime.datetime.strptime(latest_candle_date[:10], "%Y-%m-%d").date()
    elif isinstance(latest_candle_date, datetime.datetime):
        candle_date = latest_candle_date.date()
    else:
        candle_date = latest_candle_date

    expected_date = get_expected_session_date(as_of)

    if candle_date >= expected_date:
        return True, expected_date, f"Session data is up-to-date ({candle_date.strftime('%Y-%m-%d')})."
    else:
        days_behind = (expected_date - candle_date).days
        return (
            False,
            expected_date,
            f"Data pending EOD update: latest candle is {candle_date.strftime('%Y-%m-%d')}, "
            f"expected settled session is {expected_date.strftime('%Y-%m-%d')} ({days_behind}d behind).",
        )


# --- PSX Data Portal (DPS) endpoint state -------------------------------------
# PSX retired the public /timeseries/eod|int/{symbol} JSON routes (they answer
# 404/403 now) and CSRF-gated the bulk download endpoints. Once the portal has
# failed, stop hammering it for every symbol in the same run.
_DPS_STATE = {"failures": 0, "retired": False}
DPS_FAILURE_LIMIT = 3


def dps_is_retired() -> bool:
    return _DPS_STATE["retired"]


def _note_dps_result(ok: bool, reason: str = "") -> None:
    if ok:
        _DPS_STATE["failures"] = 0
        return
    _DPS_STATE["failures"] += 1
    # A 404/403 is not transient: the route is gone or gated.
    if reason.startswith("HTTP 40") or _DPS_STATE["failures"] >= DPS_FAILURE_LIMIT:
        if not _DPS_STATE["retired"]:
            print(
                "   [DPS] PSX data-portal API unavailable "
                f"({reason or 'repeated failures'}). Skipping it for the rest of this run; "
                "Yahoo Finance + the synthetic benchmark will be used."
            )
        _DPS_STATE["retired"] = True


def _http_get_json(url: str, timeout: int = 15):
    """
    GETs a JSON payload from the PSX data portal.

    Tries plain `requests` first, then curl_cffi impersonating Chrome, because the
    portal has historically served browsers while resetting other clients.
    Raises RuntimeError with the HTTP status so callers can detect a retired route.
    """
    if _DPS_STATE["retired"]:
        raise RuntimeError("PSX data-portal API disabled for this run")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    last_error = "unknown error"
    last_status = ""

    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 200:
            _note_dps_result(True)
            return resp.json()
        last_error = f"HTTP {resp.status_code}"
        last_status = f"HTTP {resp.status_code}"
    except Exception as exc:
        last_error = f"{type(exc).__name__}: {exc}"

    try:
        from curl_cffi import requests as curl_requests

        resp = curl_requests.get(url, impersonate="chrome", timeout=timeout)
        if resp.status_code == 200:
            _note_dps_result(True)
            return resp.json()
        last_error = f"HTTP {resp.status_code} (curl_cffi)"
        last_status = f"HTTP {resp.status_code}"
    except Exception as exc:
        last_error = f"{last_error}; curl_cffi {type(exc).__name__}: {exc}"

    _note_dps_result(False, last_status or last_error)
    raise RuntimeError(f"PSX feed unavailable for {url}: {last_error}")


def _fetch_from_psx_dps(clean_symbol: str) -> pd.DataFrame:
    """
    Fetches official end-of-day timeseries directly from the PSX Data Portal (DPS).
    Endpoint: https://dps.psx.com.pk/timeseries/eod/{symbol}

    NOTE ON DATA INTEGRITY:
    The PSX DPS EOD endpoint schema is strictly [timestamp, close, volume, open]
    and lacks true intraday High/Low excursions. High and Low are stored as
    max(o, c) and min(o, c) as candle bounds, but this dataset is strictly flagged
    with has_true_ohlc = False. Downstream signal engines must refuse to trigger
    live setups on this data to prevent distorted ATR and stop-loss levels.
    """
    url = f"https://dps.psx.com.pk/timeseries/eod/{clean_symbol}"
    try:
        data = _http_get_json(url, timeout=15)
    except Exception as exc:
        # Once the portal is marked retired the reason is already printed once;
        # don't repeat it for every symbol in the scan.
        if not _DPS_STATE["retired"]:
            print(f"   [DPS] {clean_symbol} unavailable: {exc}")
        return None

    rows = data.get("data", [])
    if not rows or len(rows) < 20:
        return None

    # Schema: [timestamp, close, volume, open]
    records = []
    for item in rows:
        ts, c, v, o = item[0], float(item[1]), float(item[2]), float(item[3])
        # Use explicit PKT (UTC+5) to prevent UTC servers (e.g. GitHub Actions) from shifting dates
        d = datetime.datetime.fromtimestamp(ts, tz=PKT_TZ).date()
        # Bound High/Low to max/min of Open/Close without fabricating fictional intraday wicks
        h = max(o, c)
        l = min(o, c)
        records.append({
            "Date": pd.to_datetime(d),
            "Open": round(o, 2),
            "High": round(h, 2),
            "Low": round(l, 2),
            "Close": round(c, 2),
            "Volume": int(v),
        })

    df = pd.DataFrame(records)
    df.drop_duplicates(subset=["Date"], keep="first", inplace=True)
    df.set_index("Date", inplace=True)
    df.sort_index(inplace=True)
    return df


def validate_market_data(
    df: pd.DataFrame,
    max_age_days: int = 5,
    require_true_ohlc: bool = False,
    require_settled_session: bool = False,
    as_of: datetime.datetime | None = None,
) -> tuple[bool, str, int]:
    """
    Validates that market data is fresh, non-empty, and has reasonable integrity.
    Accounts for weekends (up to 4-5 days gap over holiday/long weekends).
    If require_true_ohlc is True, rejects datasets lacking true intraday wicks.
    If require_settled_session is True, rejects datasets whose latest candle predates
    the expected completed trading session.
    Returns (is_valid, reason, data_age_days).
    """
    if df is None or df.empty or len(df) < 20:
        return False, "Insufficient historical sessions (minimum 20 required)", 999

    latest_date = df.index[-1].date() if hasattr(df.index[-1], "date") else df.index[-1]
    if as_of is not None:
        ref_date = (as_of.astimezone(PKT_TZ) if as_of.tzinfo else as_of).date()
    else:
        ref_date = datetime.date.today()
    age_days = (ref_date - latest_date).days

    if age_days < 0:
        age_days = 0  # Timestamp timezone difference

    if age_days > max_age_days:
        return False, f"Data is stale ({age_days} days old, max allowed: {max_age_days})", age_days

    # Verify standard columns
    for col in ["Open", "High", "Low", "Close", "Volume"]:
        if col not in df.columns:
            return False, f"Missing required column: {col}", age_days

    # Check for NaN in latest close
    if pd.isna(df["Close"].iloc[-1]) or df["Close"].iloc[-1] <= 0:
        return False, "Latest close price is invalid or NaN", age_days

    if require_true_ohlc and not check_has_true_ohlc(df):
        return False, "Data lacks verified intraday High/Low wicks (OHLC approximated)", age_days

    if require_settled_session:
        is_settled, expected_date, freshness_note = is_session_settled(latest_date, as_of=as_of)
        if not is_settled:
            return False, freshness_note, age_days

    return True, "Data valid and verified", age_days


def _load_preferred_cache(clean_symbol: str, cache_file: str, max_age_days: int):
    """
    Returns (df, source_label) when this symbol's cache carries a provenance
    marker from a higher-quality feed (official PSX snapshot, or a broker import)
    and the data is still fresh; otherwise (None, None).

    Precedence: official PSX exchange snapshot > broker export > scraped sources.
    """
    if not os.path.exists(cache_file):
        return None, None

    sources = (
        (f"{clean_symbol}_psx.json", "PSX official EOD"),
        (f"{clean_symbol}_broker.json", "Broker EOD import"),
    )
    for filename, label in sources:
        marker_path = os.path.join(CACHE_DIR, filename)
        if not os.path.exists(marker_path):
            continue
        try:
            with open(marker_path) as fh:
                meta = json.load(fh)
            df = pd.read_csv(cache_file, index_col=0, parse_dates=True)
            is_valid, reason, age = validate_market_data(df, max_age_days=max_age_days)
            if not is_valid:
                continue
            stamp = str(meta.get("session") or meta.get("imported_at") or "")[:10]
            return df, f"{label} ({stamp})"
        except Exception:
            continue

    return None, None


def _load_pending_psx_snapshot_bar(
    clean_symbol: str, cache_file: str, max_age_days: int
) -> tuple[pd.DataFrame | None, str | None, float | None]:
    """
    Loads a fresh single-session official PSX bar from `<SYM>_psx.json` (or legacy
    fallback from `cache_file`) so cold-cache runs can merge today's exchange close
    onto lagging vendor history instead of discarding it.
    """
    marker_path = os.path.join(CACHE_DIR, f"{clean_symbol}_psx.json")
    if not os.path.exists(marker_path):
        return None, None, None
    try:
        with open(marker_path) as fh:
            meta = json.load(fh)
        session_str = str(meta.get("session") or "")[:10]
        session_date = datetime.date.fromisoformat(session_str)
        age_days = max(0, (datetime.date.today() - session_date).days)
        if age_days > max_age_days:
            return None, None, None

        bar = None
        raw_bar = meta.get("bar")
        if isinstance(raw_bar, dict):
            req = ("Open", "High", "Low", "Close", "Volume")
            if all(k in raw_bar for k in req):
                bar = {k: float(raw_bar[k]) for k in req}
        elif os.path.exists(cache_file):
            cdf = pd.read_csv(cache_file, index_col=0, parse_dates=True)
            cdf.index = pd.to_datetime(cdf.index).tz_localize(None)
            matches = cdf[cdf.index.date == session_date]
            if not matches.empty:
                r = matches.iloc[-1]
                bar = {
                    "Open": float(r["Open"]),
                    "High": float(r["High"]),
                    "Low": float(r["Low"]),
                    "Close": float(r["Close"]),
                    "Volume": float(r["Volume"]),
                }

        if not bar:
            return None, None, None
        o, h, l, c, v = bar["Open"], bar["High"], bar["Low"], bar["Close"], bar["Volume"]
        if not all(math.isfinite(x) for x in (o, h, l, c, v)):
            return None, None, None
        if o <= 0 or c <= 0 or l <= 0 or v < 0:
            return None, None, None
        if h < max(o, c) or l > min(o, c):
            return None, None, None

        bar_df = pd.DataFrame(
            {
                "Open": [o],
                "High": [h],
                "Low": [l],
                "Close": [c],
                "Volume": [int(v)],
            },
            index=pd.DatetimeIndex([pd.Timestamp(session_date)], name="Date"),
        )
        raw_ldcp = meta.get("ldcp")
        ldcp = None
        if raw_ldcp is not None:
            ldcp_val = float(raw_ldcp)
            if math.isfinite(ldcp_val) and ldcp_val > 0:
                ldcp = ldcp_val
        return bar_df, session_str, ldcp
    except Exception:
        return None, None, None


def _merge_psx_snapshot_bar(
    history_df: pd.DataFrame,
    psx_bar_df: pd.DataFrame | None,
    ldcp: float | None = None,
) -> tuple[pd.DataFrame, bool]:
    """
    Merges an official PSX single-session bar onto historical OHLCV data.
    Skips stale snapshots older than history and guards against holiday repeats
    where the market-summary page echoes the prior session verbatim.
    """
    if (
        history_df is None
        or history_df.empty
        or psx_bar_df is None
        or psx_bar_df.empty
    ):
        return history_df, False

    hist = history_df[["Open", "High", "Low", "Close", "Volume"]].copy()
    psx = psx_bar_df[["Open", "High", "Low", "Close", "Volume"]].copy()
    hist.index = pd.to_datetime(hist.index).tz_localize(None)
    psx.index = pd.to_datetime(psx.index).tz_localize(None)

    psx_date = psx.index[-1].date()
    last_hist_date = hist.index[-1].date()
    if psx_date < last_hist_date:
        return history_df, False

    if psx_date > last_hist_date:
        prev = hist.iloc[-1]
        curr = psx.iloc[-1]
        prev_vol = float(prev["Volume"])
        prev_close = float(prev["Close"])
        ohlcv_same = all(
            abs(float(curr[col]) - float(prev[col])) <= 1e-4
            for col in ("Open", "High", "Low", "Close", "Volume")
        )
        ldcp_mismatch = (
            ldcp is None
            or (prev_close > 0 and abs(ldcp - prev_close) / prev_close > 0.002)
        )
        if prev_vol > 0 and ohlcv_same and ldcp_mismatch:
            return history_df, False

    merged = pd.concat([hist, psx])
    merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    merged.index.name = "Date"
    return merged, True


MAX_SERIES_GAP_DAYS = 15  # PSX holidays rarely exceed a week; bigger means missing data


def _trim_at_gaps(df: pd.DataFrame, max_gap_days: int = MAX_SERIES_GAP_DAYS):
    """
    Trims a price series at its most recent large gap.

    Archived backfills can leave multi-year holes (e.g. ENGRO: 2020-2025 archive +
    fresh bars from today). Computing EMA-200 across such a hole would be
    meaningless, so indicators are only ever fed a contiguous recent segment.

    Returns (frame, trimmed: bool, gap_days: int|None).
    """
    if df is None or len(df) < 2:
        return df, False, None

    index = df.index
    gaps = index.to_series().diff().dt.days
    large = gaps[gaps > max_gap_days]
    if large.empty:
        return df, False, None

    # Always cut at the most recent hole — including when it sits immediately
    # before the final bar. A short tail is then rejected by the caller's
    # minimum-history check, which is the honest outcome: indicators computed
    # across a multi-week hole are not tradeable.
    start = index.searchsorted(large.index[-1])
    return df.iloc[start:], True, int(large.iloc[-1])


def fetch_psx_stock(
    symbol: str,
    period: str = "6mo",
    max_age_days: int = 5,
    force_refresh: bool = False,
    require_settled_session: bool = False,
) -> dict:
    """
    Fetches real PSX market data with rigorous source attribution and integrity flags.
    Strictly refuses to fabricate synthetic data in production.

    Returns dict:
      {
        "symbol": str,
        "status": "OK" | "UNAVAILABLE",
        "df": pd.DataFrame | None,
        "source": str,
        "has_true_ohlc": bool,
        "last_date": str,
        "data_age_days": int,
        "is_settled": bool,
        "expected_date": str,
        "freshness_note": str,
        "error": str | None
      }
    """
    clean_symbol = symbol.strip().upper()
    cache_file = os.path.join(CACHE_DIR, f"{clean_symbol}_real.csv")
    expected_sess_date = get_expected_session_date()

    df = None
    source = "None"
    has_true_ohlc = False

    # 0. Official PSX snapshot / broker-imported EOD wins when fresh: it is the
    # exchange's own feed and covers symbols scraped sources have dropped.
    df_broker, broker_source = _load_preferred_cache(clean_symbol, cache_file, max_age_days)
    if df_broker is not None:
        df = df_broker
        has_true_ohlc = check_has_true_ohlc(df)
        source = broker_source + (" — Verified True OHLC" if has_true_ohlc else " — OHLC approximated")

    # On a cold cache (e.g. fresh CI runner), psx_snapshot.py may have saved only
    # today's single official bar. Capture it BEFORE Yahoo overwrites cache_file.
    pending_psx_bar, pending_psx_date, pending_psx_ldcp = (None, None, None)
    if df is None:
        pending_psx_bar, pending_psx_date, pending_psx_ldcp = _load_pending_psx_snapshot_bar(
            clean_symbol, cache_file, max_age_days
        )

    # 1. Try Yahoo Finance (.KA) - Primary Source for verified true OHLCV
    if df is None:
        try:
            df_yf = _fetch_from_yahoo(clean_symbol, period=period)
            if df_yf is not None:
                df_candidate, merged_psx = _merge_psx_snapshot_bar(
                    df_yf, pending_psx_bar, ldcp=pending_psx_ldcp
                )
                is_valid, reason, age = validate_market_data(
                    df_candidate,
                    max_age_days=max_age_days,
                    require_settled_session=require_settled_session,
                )
                if is_valid:
                    df = df_candidate
                    has_true_ohlc = check_has_true_ohlc(df_candidate)
                    if merged_psx:
                        source = (
                            f"PSX official EOD ({pending_psx_date}) + Yahoo Finance ({clean_symbol}.KA)"
                            + (" — Verified True OHLC" if has_true_ohlc else " — Flat Wicks")
                        )
                    else:
                        source = f"Yahoo Finance ({clean_symbol}.KA) — Verified True OHLC" if has_true_ohlc else f"Yahoo Finance ({clean_symbol}.KA) — Flat Wicks"
                    df.to_csv(cache_file)
        except Exception:
            df = None

    # 2. Try Local Cache (only if not force_refresh, cache is settled to expected date, and valid)
    if df is None and not force_refresh and os.path.exists(cache_file):
        try:
            df_cache = pd.read_csv(cache_file, index_col=0, parse_dates=True)
            df_cache, merged_psx = _merge_psx_snapshot_bar(
                df_cache, pending_psx_bar, ldcp=pending_psx_ldcp
            )
            cached_dt = df_cache.index[-1].date() if hasattr(df_cache.index[-1], "date") else df_cache.index[-1]
            # If cache is from a previous session and we require settled session or expect a newer session,
            # do not accept prematurely unless network sources have failed
            if cached_dt >= expected_sess_date or not require_settled_session:
                is_valid, reason, age = validate_market_data(
                    df_cache,
                    max_age_days=max_age_days,
                    require_settled_session=require_settled_session,
                )
                if is_valid:
                    df = df_cache
                    has_true_ohlc = check_has_true_ohlc(df_cache)
                    prefix = f"PSX official EOD ({pending_psx_date}) + " if merged_psx else ""
                    source = f"{prefix}Verified Local Cache ({clean_symbol}) — {'True OHLC' if has_true_ohlc else 'OHLC approximated'}"
                    if merged_psx:
                        df.to_csv(cache_file)
        except Exception:
            df = None

    # 3. Try Official PSX Data Portal (DPS) Fallback
    # Note: DPS EOD endpoint schema provides [ts, close, volume, open] without intraday High/Low.
    # We explicitly label source so UI and alerts display 'OHLC approximated'.
    if df is None:
        try:
            df_dps = _fetch_from_psx_dps(clean_symbol)
            if df_dps is not None:
                df_dps, merged_psx = _merge_psx_snapshot_bar(
                    df_dps, pending_psx_bar, ldcp=pending_psx_ldcp
                )
                is_valid, reason, age = validate_market_data(
                    df_dps,
                    max_age_days=max_age_days,
                    require_settled_session=require_settled_session,
                )
                if is_valid:
                    df = df_dps
                    has_true_ohlc = False  # DPS schema lacks true intraday High/Low wicks
                    prefix = f"PSX official EOD ({pending_psx_date}) + " if merged_psx else ""
                    source = f"{prefix}PSX Official Portal (DPS) — OHLC approximated (Close/Open only)"
                    df.to_csv(cache_file)
        except Exception:
            df = None

    # 4. Fallback to Local Cache if force_refresh or network failed and cache exists
    if df is None and os.path.exists(cache_file):
        try:
            df_cache = pd.read_csv(cache_file, index_col=0, parse_dates=True)
            df_cache, merged_psx = _merge_psx_snapshot_bar(
                df_cache, pending_psx_bar, ldcp=pending_psx_ldcp
            )
            is_valid, reason, age = validate_market_data(
                df_cache,
                max_age_days=max_age_days,
                require_settled_session=require_settled_session,
            )
            if is_valid:
                df = df_cache
                has_true_ohlc = check_has_true_ohlc(df_cache)
                prefix = f"PSX official EOD ({pending_psx_date}) + " if merged_psx else ""
                source = f"{prefix}Verified Local Cache ({clean_symbol}) — {'True OHLC' if has_true_ohlc else 'OHLC approximated'}"
                if merged_psx:
                    df.to_csv(cache_file)
        except Exception:
            df = None

    # 5. Final Validation & Return
    gap_trimmed, gap_days, gap_note = False, None, ""
    if df is not None:
        # Only feed indicators a contiguous recent segment: backfilled archives can
        # leave multi-year holes that would corrupt EMA/ATR calculations.
        df, gap_trimmed, gap_days = _trim_at_gaps(df)
        if df is not None and len(df) < 20:
            gap_note = (
                f"Only {len(df)} contiguous session(s) after a {gap_days}-day data gap "
                f"(minimum 20 needed for indicators)."
            )
            df = None

    if df is not None:
        latest_date_str = df.index[-1].strftime("%Y-%m-%d")
        latest_date = df.index[-1].date() if hasattr(df.index[-1], "date") else df.index[-1]
        age_days = (datetime.date.today() - latest_date).days
        is_settled, expected_date, freshness_note = is_session_settled(latest_date)
        return {
            "symbol": clean_symbol,
            "status": "OK",
            "df": df,
            "source": source,
            "has_true_ohlc": has_true_ohlc,
            "last_date": latest_date_str,
            "data_age_days": max(0, age_days),
            "is_settled": is_settled,
            "expected_date": str(expected_date),
            "freshness_note": freshness_note,
            "error": None,
            "gap_trimmed": gap_trimmed,
            "gap_days": gap_days,
        }

    # Explicit failure: Never fabricate prices!
    return {
        "symbol": clean_symbol,
        "status": "UNAVAILABLE",
        "df": None,
        "source": "None",
        "has_true_ohlc": False,
        "last_date": None,
        "data_age_days": 999,
        "is_settled": False,
        "expected_date": str(expected_sess_date),
        "freshness_note": f"Data unavailable for session {expected_sess_date}.",
        "error": gap_note or f"Real market data unavailable for {clean_symbol}. Alert skipped to maintain data integrity.",
    }


def fetch_kse100_index(force_refresh: bool = False) -> tuple[pd.DataFrame | None, dict]:
    """
    Fetches official historical timeseries for the Pakistan Stock Exchange KSE-100 Index.
    Endpoint: https://dps.psx.com.pk/timeseries/eod/KSE100
    Computes 50 EMA, 200 EMA, and evaluates the broad Macro Market Regime.

    Returns:
      (df_kse, regime_info_dict)
    """
    cache_file = os.path.join(CACHE_DIR, "KSE100_real.csv")
    expected_sess_date = get_expected_session_date()
    df_kse = None

    # 1. Try Local Cache if valid, settled to expected date, and not force_refresh
    if not force_refresh and os.path.exists(cache_file):
        try:
            df_cached = pd.read_csv(cache_file, index_col=0, parse_dates=True)
            if df_cached is not None and not df_cached.empty and len(df_cached) >= 50:
                latest_dt = df_cached.index[-1].date()
                if (datetime.date.today() - latest_dt).days <= 5 and latest_dt >= expected_sess_date:
                    df_kse = df_cached
        except Exception:
            df_kse = None

    # 2. Fetch fresh from PSX DPS if needed
    if df_kse is None:
        try:
            url = "https://dps.psx.com.pk/timeseries/eod/KSE100"
            payload = _http_get_json(url, timeout=15)
            rows = payload.get("data", [])
            if rows and len(rows) >= 50:
                records = []
                for item in rows:
                    ts, c, v, o = item[0], float(item[1]), float(item[2]), float(item[3])
                    d = datetime.datetime.fromtimestamp(ts, tz=PKT_TZ).date()
                    records.append({
                        "Date": pd.to_datetime(d),
                        "Open": round(o, 2),
                        "Close": round(c, 2),
                        "Volume": int(v),
                    })
                df_fresh = pd.DataFrame(records).drop_duplicates("Date", keep="first").set_index("Date").sort_index()
                df_kse = df_fresh
                df_kse.to_csv(cache_file)
        except Exception as exc:
            print(f"   [KSE-100] live fetch unavailable: {exc}")
            df_kse = None

    # 3. Fallback to cache if network failed
    if df_kse is None and os.path.exists(cache_file):
        try:
            df_kse = pd.read_csv(cache_file, index_col=0, parse_dates=True)
        except Exception:
            df_kse = None

    if df_kse is None or len(df_kse) < 50:
        return None, {
            "regime": "UNKNOWN",
            "is_bullish": True,  # Neutral fallback
            "close": 0.0,
            "ema50": 0.0,
            "ema200": 0.0,
            "last_date": "N/A",
            "is_settled": False,
            "expected_date": str(expected_sess_date),
            "freshness_note": "Benchmark data feed offline.",
            "note": "KSE-100 benchmark feed offline.",
            "benchmark_stale": True,
            "benchmark_age_days": None,
        }

    # Compute Moving Averages
    df_kse["EMA_20"] = df_kse["Close"].ewm(span=20, adjust=False).mean()
    df_kse["EMA_50"] = df_kse["Close"].ewm(span=50, adjust=False).mean()
    df_kse["EMA_200"] = df_kse["Close"].ewm(span=min(200, len(df_kse) - 1), adjust=False).mean()

    latest_close = float(df_kse["Close"].iloc[-1])
    latest_ema20 = float(df_kse["EMA_20"].iloc[-1])
    latest_ema50 = float(df_kse["EMA_50"].iloc[-1])
    latest_ema200 = float(df_kse["EMA_200"].iloc[-1])
    last_date = df_kse.index[-1].strftime("%Y-%m-%d")
    kse_latest_dt = df_kse.index[-1].date() if hasattr(df_kse.index[-1], "date") else df_kse.index[-1]
    is_settled, expected_date, freshness_note = is_session_settled(kse_latest_dt)

    # Benchmark trust check: if the index series has not moved for more than a week the
    # feed is blocked/extended-holiday. Gating long breakouts on a month-old index
    # silently mutes the entire swing screener, so surface it and keep the macro gate
    # neutral rather than pretending the old regime is still current.
    benchmark_age_days = max(0, (datetime.date.today() - kse_latest_dt).days)
    benchmark_stale = benchmark_age_days > 5

    if benchmark_stale:
        return df_kse, {
            "regime": "BENCHMARK_STALE",
            "is_bullish": True,
            "close": round(latest_close, 2),
            "ema20": round(latest_ema20, 2),
            "ema20": round(latest_ema20, 2),
        "ema50": round(latest_ema50, 2),
        "trend_state": _trend_state(latest_close, latest_ema20, latest_ema50, latest_ema200),
            "trend_state": _trend_state(latest_close, latest_ema20, latest_ema50, latest_ema200),
            "ema200": round(latest_ema200, 2),
            "last_date": last_date,
            "is_settled": is_settled,
            "expected_date": str(expected_date),
            "freshness_note": freshness_note,
            "note": (
                f"KSE-100 benchmark is {benchmark_age_days} days old (last bar {last_date}) — "
                "live PSX feed unreachable. Macro gate kept neutral: breakouts are not filtered "
                "on this stale index."
            ),
            "benchmark_stale": True,
            "benchmark_age_days": benchmark_age_days,
        }

    # Regime Determination:
    if latest_close >= latest_ema50 and latest_ema50 >= latest_ema200:
        regime = "BULL_MARKET"
        is_bullish = True
        note = f"KSE-100 ({latest_close:,.0f}) is trending firmly above 50 EMA ({latest_ema50:,.0f}). Full breakout participation enabled."
    elif latest_close >= latest_ema50:
        regime = "RECOVERY_ZONE"
        is_bullish = True
        note = f"KSE-100 ({latest_close:,.0f}) above 50 EMA ({latest_ema50:,.0f}) in recovery phase. Selective setups permitted."
    else:
        regime = "MARKET_CORRECTION"
        is_bullish = False
        note = f"KSE-100 ({latest_close:,.0f}) is below 50 EMA ({latest_ema50:,.0f}). Broad market in correction: Long breakouts suppressed to preserve cash."

    return df_kse, {
        "regime": regime,
        "is_bullish": is_bullish,
        "close": round(latest_close, 2),
        "ema20": round(latest_ema20, 2),
        "ema50": round(latest_ema50, 2),
        "trend_state": _trend_state(latest_close, latest_ema20, latest_ema50, latest_ema200),
        "ema200": round(latest_ema200, 2),
        "last_date": last_date,
        "is_settled": is_settled,
        "expected_date": str(expected_date),
        "freshness_note": freshness_note,
        "note": note,
        "benchmark_stale": False,
        "benchmark_age_days": benchmark_age_days,
    }


def _trend_state(close: float, ema20: float, ema50: float, ema200: float) -> str:
    """
    Classifies the market trend for the macro gate.

    bull       - index above its 50 EMA (established uptrend: all longs allowed)
    early      - above the 20 EMA but below the 50 EMA (recovery: longs allowed)
    correction - below the 20 EMA but above the 200 EMA (defensive: no longs)
    bear       - below the 200 EMA (cash preservation: no longs)
    """
    if close >= ema50:
        return "bull"
    if close >= ema20:
        return "early"
    if close >= ema200:
        return "correction"
    return "bear"


def build_synthetic_benchmark(frames: dict) -> tuple:
    """
    Builds an equal-weight benchmark from the symbols we actually fetched.

    PSX's public KSE-100 history endpoint is retired, so relying on it leaves the
    macro gate permanently stale. This constructs a self-contained proxy instead:
    each constituent's close is rebased to 100 at its first available session and
    the cross-section is averaged per date, which behaves like an equal-weight
    index of the watchlist.

    Args:
        frames: {symbol: {"df": DataFrame}} or {symbol: DataFrame}

    Returns:
        (df_benchmark, regime_info) using the same regime rules and keys as
        fetch_kse100_index(), with benchmark_source="synthetic_equal_weight".
    """
    closes = {}
    for sym, payload in (frames or {}).items():
        df = payload.get("df") if isinstance(payload, dict) else payload
        if df is None or df.empty or "Close" not in df.columns:
            continue
        series = df["Close"].dropna()
        if len(series) < 30 or float(series.iloc[0]) <= 0:
            continue
        closes[sym] = series / float(series.iloc[0]) * 100.0

    expected_sess_date = get_expected_session_date()

    if len(closes) < 10:
        return None, {
            "regime": "UNKNOWN",
            "is_bullish": True,
            "close": 0.0,
            "ema50": 0.0,
            "ema200": 0.0,
            "last_date": "N/A",
            "is_settled": False,
            "expected_date": str(expected_sess_date),
            "freshness_note": "Not enough constituents for a synthetic benchmark.",
            "note": "Benchmark unavailable: too few symbols returned data.",
            "benchmark_stale": True,
            "benchmark_age_days": None,
            "benchmark_source": "synthetic_equal_weight",
            "constituents": len(closes),
        }

    panel = pd.DataFrame(closes)
    index_series = panel.mean(axis=1).dropna()
    index_series = index_series[index_series > 0]
    if len(index_series) < 50:
        return None, {
            "regime": "UNKNOWN",
            "is_bullish": True,
            "close": 0.0,
            "ema50": 0.0,
            "ema200": 0.0,
            "last_date": "N/A",
            "is_settled": False,
            "expected_date": str(expected_sess_date),
            "freshness_note": "Synthetic benchmark history too short.",
            "note": "Benchmark unavailable: insufficient history.",
            "benchmark_stale": True,
            "benchmark_age_days": None,
            "benchmark_source": "synthetic_equal_weight",
            "constituents": len(closes),
        }

    df_bench = index_series.to_frame(name="Close")
    df_bench["EMA_20"] = df_bench["Close"].ewm(span=20, adjust=False).mean()
    df_bench["EMA_50"] = df_bench["Close"].ewm(span=50, adjust=False).mean()
    df_bench["EMA_200"] = df_bench["Close"].ewm(span=min(200, len(df_bench) - 1), adjust=False).mean()

    latest_close = float(df_bench["Close"].iloc[-1])
    latest_ema20 = float(df_bench["EMA_20"].iloc[-1])
    latest_ema50 = float(df_bench["EMA_50"].iloc[-1])
    latest_ema200 = float(df_bench["EMA_200"].iloc[-1])
    last_dt = df_bench.index[-1]
    last_date = last_dt.strftime("%Y-%m-%d")
    is_settled, expected_date, freshness_note = is_session_settled(last_dt)

    if latest_close >= latest_ema50 and latest_ema50 >= latest_ema200:
        regime, is_bullish = "BULL_MARKET", True
        note = (
            f"Synthetic equal-weight benchmark ({len(closes)} names) at {latest_close:,.1f} is above its "
            f"50 EMA ({latest_ema50:,.1f}) and 200 EMA. Full breakout participation enabled."
        )
    elif latest_close >= latest_ema50:
        regime, is_bullish = "RECOVERY_ZONE", True
        note = (
            f"Synthetic equal-weight benchmark ({len(closes)} names) at {latest_close:,.1f} is above its "
            f"50 EMA ({latest_ema50:,.1f}) in recovery. Selective setups permitted."
        )
    else:
        regime, is_bullish = "MARKET_CORRECTION", False
        note = (
            f"Synthetic equal-weight benchmark ({len(closes)} names) at {latest_close:,.1f} is below its "
            f"50 EMA ({latest_ema50:,.1f}). Broad market in correction: long breakouts suppressed."
        )

    return df_bench, {
        "regime": regime,
        "is_bullish": is_bullish,
        "close": round(latest_close, 2),
        "ema20": round(latest_ema20, 2),
        "ema50": round(latest_ema50, 2),
        "trend_state": _trend_state(latest_close, latest_ema20, latest_ema50, latest_ema200),
        "ema200": round(latest_ema200, 2),
        "last_date": last_date,
        "is_settled": is_settled,
        "expected_date": str(expected_date),
        "freshness_note": freshness_note,
        "note": note + " Source: equal-weight watchlist proxy (PSX index feed retired).",
        "benchmark_stale": False,
        "benchmark_age_days": max(0, (datetime.date.today() - last_dt.date()).days),
        "benchmark_source": "synthetic_equal_weight",
        "constituents": len(closes),
    }


def generate_isolated_test_data(
    days: int = 120,
    base_price: float = 100.0,
    end_date: datetime.date | str | None = None,
) -> pd.DataFrame:
    """
    Quarantined synthetic dataset generator strictly for automated unit tests.
    Never imported or used in production alert pipelines.
    Explicitly handles weekends: if end_date falls on Saturday/Sunday, snaps
    to the preceding Friday so that date generation is deterministic, avoids
    calendar gaps, and guarantees exactly `days` rows without weekend under-counting.
    """
    import numpy as np
    if end_date is None:
        end_date = datetime.date.today()
    elif isinstance(end_date, str):
        end_date = datetime.date.fromisoformat(end_date)

    # Snap weekend end_date to preceding Friday to ensure clean business day calendar
    if hasattr(end_date, "weekday"):
        if end_date.weekday() == 5:  # Saturday
            end_date = end_date - datetime.timedelta(days=1)
        elif end_date.weekday() == 6:  # Sunday
            end_date = end_date - datetime.timedelta(days=2)

    dates = pd.date_range(end=end_date, periods=days, freq="B")
    np.random.seed(42)
    returns = np.random.normal(0.001, 0.018, size=len(dates))
    prices = base_price * np.cumprod(1 + returns)
    records = []
    for d, c in zip(dates, prices):
        vol = int(np.random.uniform(500000, 2000000))
        records.append({
            "Date": d,
            "Open": round(float(c * 0.995), 2),
            "High": round(float(c * 1.015), 2),
            "Low": round(float(c * 0.985), 2),
            "Close": round(float(c), 2),
            "Volume": vol,
        })
    df = pd.DataFrame(records).set_index("Date")
    return df
