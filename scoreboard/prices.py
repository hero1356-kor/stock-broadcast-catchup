"""일봉 시세 소스. 네트워크는 채점 시점에만 쓰고, 받은 값은 파일로 캐시한다.

설계 원칙
- 봉(bars)은 '확정 종가'와 '미확정(장중)'을 구분한다. close가 없으면 그 세션은 쓸 수 없다.
- 캐시에는 fetched_at을 남긴다. 채점 실행이 언제 어떤 값을 봤는지가 남아야 재현이 된다.
- 미래 정보 차단은 세션 단위로 강제한다: 진입 세션은 decision_at의 거래일보다 반드시 뒤여야 한다.

주의: Yahoo chart는 '거래소 공식 확정치'가 아니라 참고 시세다. 채점 결과에는 source를 남기고,
정정·권리락이 반영된 adjusted 값이 필요하면 별도 소스로 교체해야 한다.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class Bar:
    date: str  # 2026-11-20
    open: float | None
    high: float | None
    low: float | None
    close: float | None

    @property
    def confirmed(self) -> bool:
        return self.open is not None and self.close is not None and self.close > 0


class BarSeries:
    """날짜 오름차순 일봉. 거래일 목록(sessions)으로도 쓴다."""

    def __init__(self, symbol: str, bars: Iterable[Bar], *, fetched_at: str, source: str) -> None:
        self.symbol = symbol
        self.source = source
        self.fetched_at = fetched_at
        self.bars = {bar.date: bar for bar in bars}
        self.sessions = sorted(self.bars)

    def bar(self, date: str) -> Bar | None:
        return self.bars.get(date)

    def close(self, date: str) -> float | None:
        bar = self.bars.get(date)
        return bar.close if bar and bar.confirmed else None


class PriceSourceError(RuntimeError):
    """시세를 받지 못했을 때. 채점은 이 경우 미평가로 남기고 계속 간다."""


class YahooDailySource:
    """Yahoo chart API 일봉. 공개 지수·종목·환율 조회에는 인증이 필요 없다."""

    URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range}&interval=1d"

    def __init__(self, cache_dir: Path, *, timeout: int = 30, range_: str = "6mo") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.range = range_

    def _cache_path(self, symbol: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in ".-_" else "_" for ch in symbol)
        return self.cache_dir / f"{safe}.json"

    def load(self, symbol: str, *, refresh: bool = False) -> BarSeries:
        path = self._cache_path(symbol)
        if path.exists() and not refresh:
            return self._from_cache(symbol, path)
        try:
            series = self._fetch(symbol)
        except Exception as error:  # 네트워크·응답 형식 모두 캐시로 되돌린다.
            if path.exists():
                return self._from_cache(symbol, path)
            raise PriceSourceError(f"{symbol}: {type(error).__name__}: {error}") from error
        path.write_text(
            json.dumps(
                {
                    "symbol": series.symbol,
                    "fetched_at": series.fetched_at,
                    "source": series.source,
                    "bars": [bar.__dict__ for bar in series.bars.values()],
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        return series

    def _from_cache(self, symbol: str, path: Path) -> BarSeries:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return BarSeries(
            payload["symbol"],
            [Bar(**row) for row in payload["bars"]],
            fetched_at=payload["fetched_at"],
            source=payload["source"],
        )

    def _fetch(self, symbol: str) -> BarSeries:
        url = self.URL.format(symbol=urllib.parse.quote(symbol), range=self.range)
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.load(response)
        result = (payload.get("chart") or {}).get("result")
        if not result:
            raise RuntimeError(f"no chart result for {symbol}: {payload.get('chart', {}).get('error')}")
        result = result[0]
        quote = result["indicators"]["quote"][0]
        bars: list[Bar] = []
        for index, stamp in enumerate(result["timestamp"]):
            day = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d")
            bars.append(
                Bar(
                    date=day,
                    open=_clean(quote["open"][index]),
                    high=_clean(quote["high"][index]),
                    low=_clean(quote["low"][index]),
                    close=_clean(quote["close"][index]),
                )
            )
        return BarSeries(
            result["meta"]["symbol"],
            bars,
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            source="yahoo-chart-v8",
        )


def _clean(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number <= 0 or number != number:
        return None
    return number


class NaverDailySource:
    """네이버 금융 일별 시세. 한국 지수·개별 종목의 확정 종가를 준다.

    Yahoo ^KS11은 2026-12-01 봉이 비어 있는 등 결측이 있어(장 마감 뒤에도 close 없음),
    한국 심볼은 이 소스를 먼저 쓴다. 응답은 JSON이 아니라 자바스크립트 배열 문자열이라
    정규식으로 숫자 행만 읽는다.
    """

    URL = (
        "https://api.finance.naver.com/siseJson.naver"
        "?symbol={symbol}&requestType=1&startTime={start}&endTime={end}&timeframe=day"
    )
    ROW = re.compile(
        r'\[\s*"(\d{8})"\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)'
    )

    def __init__(self, cache_dir: Path, *, timeout: int = 30, days: int = 200) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.days = days

    def _cache_path(self, symbol: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in ".-_" else "_" for ch in symbol)
        return self.cache_dir / f"naver-{safe}.json"

    def load(self, symbol: str, *, refresh: bool = False) -> BarSeries:
        path = self._cache_path(symbol)
        if path.exists() and not refresh:
            return self._from_cache(path)
        try:
            series = self._fetch(symbol)
        except Exception as error:
            if path.exists():
                return self._from_cache(path)
            raise PriceSourceError(f"naver {symbol}: {type(error).__name__}: {error}") from error
        path.write_text(
            json.dumps(
                {
                    "symbol": series.symbol,
                    "fetched_at": series.fetched_at,
                    "source": series.source,
                    "bars": [bar.__dict__ for bar in series.bars.values()],
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        return series

    def _from_cache(self, path: Path) -> BarSeries:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return BarSeries(
            payload["symbol"],
            [Bar(**row) for row in payload["bars"]],
            fetched_at=payload["fetched_at"],
            source=payload["source"],
        )

    @classmethod
    def parse_rows(cls, raw: str) -> list[Bar]:
        bars: list[Bar] = []
        for row in cls.ROW.finditer(raw):
            day, open_, high, low, close = row.groups()
            bars.append(
                Bar(
                    date=f"{day[:4]}-{day[4:6]}-{day[6:]}",
                    open=_clean(open_),
                    high=_clean(high),
                    low=_clean(low),
                    close=_clean(close),
                )
            )
        return bars

    def _fetch(self, symbol: str) -> BarSeries:
        end = datetime.now(timezone(timedelta(hours=9)))
        start = end - timedelta(days=self.days)
        url = self.URL.format(symbol=symbol, start=start.strftime("%Y%m%d"), end=end.strftime("%Y%m%d"))
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        bars = self.parse_rows(raw)
        if not bars:
            raise RuntimeError(f"no rows for {symbol}")
        return BarSeries(
            symbol,
            bars,
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            source="naver-sise-json",
        )


# 네이버에서 일별 시세를 받는 심볼.
# 지수만 네이버를 쓴다. 지수 값은 두 소스가 같고, Yahoo ^KS11은 2026-12-01 봉이 비어 있다.
# 개별 종목은 Yahoo를 쓴다 — 브리핑이 인용한 종목 종가(예: 11-20 삼성전자 183,100)와 Yahoo가 일치하고
# 네이버 값(180,900)은 어긋나기 때문이다. 한 심볼을 두 소스로 섞지 않는다.
NAVER_SYMBOLS = {
    "^KS11": "KOSPI",
    "^KQ11": "KOSDAQ",
}


class PriceRouter:
    """한국 심볼은 네이버(확정 종가), 그 밖의 심볼은 Yahoo. 한 심볼은 한 실행에서 한 소스만 쓴다."""

    def __init__(self, cache_dir: Path, **kwargs) -> None:
        self.naver = NaverDailySource(cache_dir, **kwargs)
        self.yahoo = YahooDailySource(cache_dir, **kwargs)

    def load(self, symbol: str, *, refresh: bool = False) -> BarSeries:
        if symbol in NAVER_SYMBOLS:
            try:
                return self.naver.load(NAVER_SYMBOLS[symbol], refresh=refresh)
            except PriceSourceError:
                series = self.yahoo.load(symbol, refresh=refresh)
                series.source = f"{series.source} (naver 실패로 대체)"
                return series
        return self.yahoo.load(symbol, refresh=refresh)


def fixture_series(symbol: str, rows: list[dict]) -> BarSeries:
    """테스트·재현용. rows = [{"date": "2026-11-20", "open": 1, "close": 2}, ...]"""
    return BarSeries(
        symbol,
        [Bar(date=r["date"], open=r.get("open"), high=r.get("high"), low=r.get("low"), close=r.get("close")) for r in rows],
        fetched_at="fixture",
        source="fixture",
    )
