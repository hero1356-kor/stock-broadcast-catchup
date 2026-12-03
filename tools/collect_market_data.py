"""아침 주식·기술 브리핑용 시장 데이터 수집기 (표준 라이브러리만 사용).

실행:
    python3 tools/collect_market_data.py --out work/market_snapshot.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9))
ET_WINTER = timezone(timedelta(hours=-5))  # 11월~3월 EST; 필요 시 zoneinfo 사용
try:
    from zoneinfo import ZoneInfo

    ET_TZ = ZoneInfo("America/New_York")
except Exception:
    ET_TZ = ET_WINTER

SYMBOLS: list[tuple[str, str, str]] = [
    # (category, label, symbol)
    ("us_index", "S&P 500", "^GSPC"),
    ("us_index", "NASDAQ Composite", "^IXIC"),
    ("us_index", "NASDAQ 100", "^NDX"),
    ("us_index", "Dow Jones", "^DJI"),
    ("us_index", "SOX", "^SOX"),
    ("us_index", "Russell 2000", "^RUT"),
    ("macro", "VIX", "^VIX"),
    ("macro", "US 10Y", "^TNX"),
    ("macro", "US 2Y (Futures)", "2YY=F"),
    ("macro", "DXY", "DX-Y.NYB"),
    ("macro", "USD/KRW", "KRW=X"),
    ("macro", "WTI", "CL=F"),
    ("macro", "Gold", "GC=F"),
    ("macro", "Bitcoin", "BTC-USD"),
    ("kr_market", "KOSPI", "^KS11"),
    ("kr_market", "KOSDAQ", "^KQ11"),
    ("kr_stock", "삼성전자", "005930.KS"),
    ("kr_stock", "SK하이닉스", "000660.KS"),
    ("us_stock", "NVIDIA", "NVDA"),
    ("us_stock", "AMD", "AMD"),
    ("us_stock", "Micron", "MU"),
    ("us_stock", "Broadcom", "AVGO"),
    ("us_stock", "Marvell", "MRVL"),
    ("us_stock", "Coherent", "COHR"),
    ("us_stock", "Applied Materials", "AMAT"),
    ("us_stock", "Lam Research", "LRCX"),
    ("us_stock", "ASML", "ASML"),
    ("us_stock", "TSMC", "TSM"),
    ("us_stock", "Microsoft", "MSFT"),
    ("us_stock", "Alphabet", "GOOGL"),
    ("us_stock", "Amazon", "AMZN"),
    ("us_stock", "Meta", "META"),
    ("us_stock", "Apple", "AAPL"),
    ("us_stock", "Oracle", "ORCL"),
    ("us_stock", "Tesla", "TSLA"),
    ("us_stock", "Palo Alto Networks", "PANW"),
]


def _fetch_one(item: tuple[str, str, str]) -> dict[str, Any]:
    category, label, symbol = item
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        res = payload["chart"]["result"][0]
        meta = res["meta"]
        closes = [c for c in res.get("indicators", {}).get("quote", [{}])[0].get("close", []) if c is not None]
        timestamps = res.get("timestamp", [])

        price = meta.get("regularMarketPrice")
        prev_close = meta.get("chartPreviousClose")
        if len(closes) >= 2:
            prev_close = closes[-2]

        pct = None
        if price is not None and prev_close:
            pct = round((price - prev_close) / prev_close * 100.0, 2)

        mkt_ts = meta.get("regularMarketTime")
        if not mkt_ts and timestamps:
            mkt_ts = timestamps[-1]

        dt_kst = datetime.fromtimestamp(mkt_ts, KST).strftime("%Y-%m-%d %H:%M KST") if mkt_ts else None
        dt_et = datetime.fromtimestamp(mkt_ts, ET_TZ).strftime("%Y-%m-%d %H:%M ET") if mkt_ts else None

        # 장중/종가 판정 (미국 주식/지수 기준 16:00 ET 이후면 종가, 한국 주식은 15:30 KST 이후면 종가)
        session_status = "확인 불가"
        if mkt_ts:
            if category in ("kr_market", "kr_stock"):
                t_kst = datetime.fromtimestamp(mkt_ts, KST)
                session_status = "장마감(확정)" if (t_kst.hour > 15 or (t_kst.hour == 15 and t_kst.minute >= 30)) else "장중"
            elif category in ("us_index", "us_stock"):
                t_et = datetime.fromtimestamp(mkt_ts, ET_TZ)
                now_et = datetime.now(ET_TZ)
                if t_et.date() < now_et.date() or (t_et.hour > 16 or (t_et.hour == 16 and t_et.minute >= 0)):
                    session_status = "정규장 마감"
                else:
                    session_status = "장중(미확정)"
            else:
                session_status = "최근 관측치"

        return {
            "category": category,
            "label": label,
            "symbol": symbol,
            "price": round(price, 2) if isinstance(price, float) else price,
            "prev_close": round(prev_close, 2) if isinstance(prev_close, float) else prev_close,
            "change_pct": pct,
            "observed_kst": dt_kst,
            "observed_et": dt_et,
            "session_status": session_status,
            "currency": meta.get("currency"),
            "ok": True,
        }
    except Exception as exc:
        return {
            "category": category,
            "label": label,
            "symbol": symbol,
            "ok": False,
            "error": str(exc),
        }


def collect_all() -> dict[str, Any]:
    now_kst = datetime.now(KST)
    now_et = datetime.now(ET_TZ)
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        rows = list(pool.map(_fetch_one, SYMBOLS))

    return {
        "collected_at_kst": now_kst.strftime("%Y-%m-%d %H:%M:%S KST"),
        "collected_at_et": now_et.strftime("%Y-%m-%d %H:%M:%S ET"),
        "ok_count": sum(1 for r in rows if r.get("ok")),
        "total_count": len(rows),
        "items": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    data = collect_all()
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
