"""브리핑 발행 검사 게이트 (Briefing Gate).

목적: '만들었다'와 '보낼 수 있는 상태다'를 분리한다. 통과·실패·미확인 세 상태만 내보내고,
실패하면 영구 링크를 만들지 않는다. `market-briefs/V6_STYLE.md`의 산문 규칙을 실행 가능한
검사로 옮긴 것이며, 규칙마다 실제로 났던 사고를 하나씩 막는다.

검사 항목(규칙 ID)
  F01 HTML 존재·최소 크기
  F02 음성용 TXT 존재·최소 길이
  F03 파일명 규칙(YYYY-MM-DD-HHMM)
  F04 status.json 신선도(date_kst·ready) — 있으면 검사, 없으면 미확인
  S01 필수 섹션 존재와 순서
  S02 금지 문자열(sandbox·localhost·file:// 등)
  S03 DATA CUT 메타데이터 존재와 날짜 일치
  S04 결론 블록 존재('핵심 결론', class=conclusion)
  L01 링크 스킴 검사(https만)
  L02 링크 생존 검사(기본 꺼짐)
  T01 TXT의 날짜 표기가 파일명 날짜와 일치
  T02 TXT의 시각 표기가 파일명 시각과 ±10분 이내
  C01 단정적 수익 보장 표현
  N01 빈 값 표시('—', 'N/A')가 있는데 '확인 불가'/'미확정' 표기가 없음

게이트 판정과 별개로 '발행기 위생(housekeeping)' 검사가 있다. F04(status.json 정체)는
브리핑 본문의 결함이 아니라 발행 파이프라인의 결함이므로, 화면에서는 본문 판정과 분리해
보여 준다(내용 판정을 발행기 문제로 흐리지 않기 위해서다).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

STATUS_ORDER = {"PASS": 0, "UNKNOWN": 1, "FAIL": 2}
HOUSEKEEPING_RULES = {"F04"}
PROFILES_DIR = Path(__file__).resolve().parents[1] / "tools" / "profiles"


@dataclass
class Check:
    rule: str
    status: str  # PASS | FAIL | UNKNOWN
    message: str
    evidence: list[str] = field(default_factory=list)
    optional: bool = False  # 선택 검사는 종합 판정을 좌우하지 않는다(예: 링크 생존 검사 미실행)


@dataclass
class Report:
    target: str
    checks: list[Check] = field(default_factory=list)

    def add(self, rule: str, status: str, message: str, evidence: list[str] | None = None, *, optional: bool = False) -> None:
        self.checks.append(Check(rule, status, message, evidence or [], optional))

    def _worst(self, checks: list[Check]) -> str:
        worst = max((STATUS_ORDER[check.status] for check in checks), default=0)
        return {0: "PASS", 1: "UNKNOWN", 2: "FAIL"}[worst]

    @property
    def status(self) -> str:
        return self._worst([check for check in self.checks if not check.optional])

    @property
    def content_status(self) -> str:
        """브리핑 본문(발행기 위생 규칙 제외)만의 판정."""
        return self._worst(
            [check for check in self.checks if not check.optional and check.rule not in HOUSEKEEPING_RULES]
        )

    @property
    def housekeeping(self) -> list[Check]:
        return [check for check in self.checks if check.rule in HOUSEKEEPING_RULES]

    def to_dict(self) -> dict:
        return {
            "target": self.target,
            "status": self.status,
            "content_status": self.content_status,
            "checks": [check.__dict__ for check in self.checks],
        }


def strip_tags(html: str) -> str:
    body = re.sub(r"<style.*?</style>", " ", html, flags=re.S)
    body = re.sub(r"<script.*?</script>", " ", body, flags=re.S)
    body = re.sub(r"<br\s*/?>", "\n", body)
    text = re.sub(r"<[^>]+>", "\n", body)
    import html as html_module

    lines = [line.strip() for line in html_module.unescape(text).split("\n")]
    return "\n".join(line for line in lines if line)


def section_titles(html: str) -> list[str]:
    """문서 순서대로 섹션 제목을 모은다(h2 + 결론 블록 라벨 + Editorial C 구조)."""
    marks: list[tuple[int, str]] = []
    num_spans = [
        (m.start(), m.end(), m.group(1).strip())
        for m in re.finditer(r'<span[^>]*class=["\']num["\'][^>]*>(\d+)</span>', html)
    ]
    for match in re.finditer(r"<h2[^>]*>(.*?)</h2>", html, flags=re.S):
        title = strip_tags(match.group(1)).replace("\n", " ").strip()
        prefix = next((n for _, end, n in num_spans if 0 <= match.start() - end <= 10), "")
        full = f"{prefix} {title}".strip() if prefix and not title.startswith(prefix) else title
        marks.append((match.start(), full))
    for match in re.finditer(r"<h3[^>]*>\s*(상승 요인|위험 요인)\s*</h3>", html):
        marks.append((match.start(), match.group(1).strip()))
    for match in re.finditer(r"""class=["'](?:label|eyebrow)["'][^>]*>\s*(핵심 결론[^<]*)<""", html):
        marks.append((match.start(), match.group(1).strip()))
    for match in re.finditer(r"<b[^>]*>\s*(핵심 결론|Sources)\s*</b>", html):
        marks.append((match.start(), match.group(1).strip()))
    marks.sort()
    return [title for _, title in marks]


def brief_day(path: Path) -> str:
    return "-".join(path.stem.split("-")[:3])


def brief_clock(path: Path) -> str | None:
    parts = path.stem.split("-")
    if len(parts) < 4 or not re.fullmatch(r"\d{4}", parts[3]):
        return None
    return f"{parts[3][:2]}:{parts[3][2:]}"


def resolve_profile(day: str, channel: str, profiles_dir: Path | None = None) -> Path | None:
    """브리핑 날짜로 그 시대의 양식 프로필을 고른다. 없으면 None(미확인)."""
    directory = Path(profiles_dir or PROFILES_DIR)
    index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    for era in index.get("channels", {}).get(channel, []):
        start, end = era.get("from"), era.get("to")
        if start <= day and (end is None or day <= end):
            return directory / era["profile"]
    return None


def _profile(profile_path: Path) -> dict:
    return json.loads(profile_path.read_text(encoding="utf-8"))


def check_file_pair(report: Report, path: Path, profile: dict) -> str | None:
    name_rule = re.compile(profile["filename_pattern"])
    if not name_rule.match(path.stem):
        report.add("F03", "FAIL", f"파일명이 규칙과 다름: {path.name} (기대: {profile['filename_pattern']})")
        return None
    report.add("F03", "PASS", f"파일명 규칙 일치: {path.stem}")
    minimum_html = int(profile.get("min_html_bytes", 8000))
    if path.stat().st_size < minimum_html:
        report.add("F01", "FAIL", f"HTML이 너무 작음: {path.stat().st_size}B < {minimum_html}B")
    else:
        report.add("F01", "PASS", f"HTML {path.stat().st_size:,}B")
    txt = path.with_suffix(".txt")
    minimum_txt = int(profile.get("min_txt_chars", 400))
    if not txt.exists():
        report.add("F02", "FAIL", f"음성용 TXT 없음: {txt.name}")
        return None
    text = txt.read_text(encoding="utf-8").strip()
    if len(text) < minimum_txt:
        report.add("F02", "FAIL", f"TXT가 너무 짧음: {len(text)}자 < {minimum_txt}자")
    else:
        report.add("F02", "PASS", f"TXT {len(text)}자")
    return text


def check_sections(report: Report, html: str, profile: dict) -> None:
    titles = section_titles(html)
    required = profile["required_sections"]
    positions: list[tuple[int, str]] = []
    missing: list[str] = []
    for item in required:
        pattern = re.compile(item["pattern"])
        found = next((i for i, title in enumerate(titles) if pattern.search(title)), None)
        if found is None:
            missing.append(item["name"])
        else:
            positions.append((found, item["name"]))
    if missing:
        report.add("S01", "FAIL", "필수 섹션 누락: " + ", ".join(missing), titles)
        return
    ordered = [name for _, name in sorted(positions)]
    expected = [item["name"] for item in required]
    if ordered != expected:
        report.add("S01", "FAIL", f"섹션 순서 이탈: 실제 {ordered} / 기준 {expected}")
        return
    extra = [
        title
        for title in titles
        # 상단 헤드라인(h2)은 문장이다. 섹션 제목은 문장 종결로 끝나지 않는다.
        if not re.search(r"(다|요)[.!?]?$|[.!?]$", title)
        and len(title) <= 120
        and not any(re.compile(item["pattern"]).search(title) for item in required)
        and not any(re.compile(p).search(title) for p in profile.get("allowed_extra_sections", []))
    ]
    if extra:
        report.add("S01", "UNKNOWN", f"기준에 없는 섹션: {extra}")
    else:
        report.add("S01", "PASS", f"필수 섹션 {len(required)}개 순서 일치")


def check_forbidden(report: Report, html: str, text: str, profile: dict) -> None:
    haystack = html + "\n" + text
    # 코드 자리표시자는 대소문자를 구분해 토큰 경계로만 찾는다('financing'의 'nan' 같은 오탐 방지).
    hits = [
        token
        for token in profile.get("forbidden_strings", [])
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])", haystack)
        or (token.islower() and token in haystack.lower())
    ]
    if hits:
        report.add("S02", "FAIL", "금지 문자열 발견: " + ", ".join(hits), hits)
    else:
        report.add("S02", "PASS", "금지 문자열 없음")

    claims = [token for token in profile.get("forbidden_claims", []) if token in haystack]
    if claims:
        report.add("C01", "FAIL", "단정적 수익 표현: " + ", ".join(claims), claims)
    else:
        report.add("C01", "PASS", "수익 보장 표현 없음")


def check_datacut(report: Report, html: str, path: Path) -> None:
    text = strip_tags(html)
    found = re.search(r"DATA CUT\s*[·:]?\s*(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})", text)
    if not found:
        report.add("S03", "FAIL", "DATA CUT 메타데이터 없음")
        return
    day, clock = found.group(1), found.group(2)
    expected_day = brief_day(path)
    if day != expected_day:
        report.add("S03", "FAIL", f"DATA CUT 날짜 불일치: {day} vs 파일명 {expected_day}")
        return
    clock_label = brief_clock(path) or "00:00"
    limit = 30
    published = datetime.strptime(f"{expected_day} {clock_label}", "%Y-%m-%d %H:%M")
    cut = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M")
    delta = (cut - published).total_seconds() / 60
    if cut > published:
        report.add("S03", "FAIL", f"DATA CUT이 발행 시각보다 미래: {clock} > {clock_label}")
    elif delta < -limit:
        report.add("S03", "UNKNOWN", f"DATA CUT이 발행 {abs(int(delta))}분 전")
    else:
        report.add("S03", "PASS", f"DATA CUT {day} {clock} (발행 대비 {int(delta)}분)")


def check_conclusion(report: Report, html: str) -> None:
    if re.search(r"""class=["']conclusion["']""", html) and "핵심 결론" in html:
        report.add("S04", "PASS", "결론 블록 있음")
    else:
        report.add("S04", "FAIL", "결론 블록(class=conclusion) 없음")


def check_links(report: Report, html: str, *, live: bool, timeout: int = 8) -> None:
    hrefs = sorted(set(re.findall(r'href="([^"]+)"', html)))
    external = [href for href in hrefs if href.startswith(("http://", "https://"))]
    insecure = [href for href in external if href.startswith("http://")]
    if insecure:
        report.add("L01", "FAIL", f"http 링크 {len(insecure)}개", insecure)
    else:
        report.add("L01", "PASS", f"외부 링크 {len(external)}개 모두 https")
    if not live:
        report.add("L02", "UNKNOWN", "링크 생존 검사 미실행(--check-links)", optional=True)
        return
    dead, blocked = [], []
    for href in external:
        status = _head(href, timeout=timeout)
        if status is None:
            dead.append(href)
        elif status in {401, 403, 429}:
            blocked.append(f"{status} {href}")
    if dead:
        report.add("L02", "FAIL", f"응답 없는 링크 {len(dead)}개", dead)
    elif blocked:
        report.add("L02", "UNKNOWN", f"자동 접근 차단 {len(blocked)}개(사람이 확인)", blocked)
    else:
        report.add("L02", "PASS", f"링크 {len(external)}개 응답 확인")


def _head(url: str, *, timeout: int) -> int | None:
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code
        except Exception:
            continue
    return None


def check_txt_date(report: Report, text: str, path: Path) -> None:
    expected_day = brief_day(path)
    year, month, day = expected_day.split("-")
    korean = f"{int(month)}월 {int(day)}일"
    if korean not in text:
        report.add("T01", "FAIL", f"TXT에 '{korean}' 표기 없음")
    else:
        report.add("T01", "PASS", f"TXT 날짜 '{korean}' 일치")
    clock_match = re.search(r"(오전|오후)\s*(\d{1,2})시\s*(\d{1,2})?분?", text)
    clock_label = brief_clock(path)
    if not clock_match or clock_label is None:
        report.add("T02", "UNKNOWN", "TXT에서 시각 표기를 찾지 못함")
        return
    hour = int(clock_match.group(2)) % 12
    if clock_match.group(1) == "오후":
        hour += 12
    minute = int(clock_match.group(3) or 0)
    declared = int(clock_label[:2]) * 60 + int(clock_label[3:])
    spoken = hour * 60 + minute
    gap = abs(declared - spoken)
    if gap > 10:
        report.add("T02", "FAIL", f"TXT 시각 불일치: {clock_match.group(0)} vs 파일명 {clock_label}")
    else:
        report.add("T02", "PASS", f"TXT 시각 {clock_match.group(0)} (차이 {gap}분)")


def check_empty_values(report: Report, html: str) -> None:
    text = strip_tags(html)
    empties = len(re.findall(r"(^|\n)[—\-–]+(\n|$)", text)) + len(re.findall(r"\bN/A\b", text))
    if empties and "확인 불가" not in text and "미확정" not in text:
        report.add("N01", "UNKNOWN", f"빈 값 표시 {empties}개인데 '확인 불가/미확정' 표기가 없음")
    else:
        report.add("N01", "PASS", f"빈 값 {empties}개·미확정 표기 규칙 확인")


BRIEF_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-\d{4}\.html$")


def latest_brief_day(path: Path) -> str | None:
    """같은 폴더에서 가장 최근 브리핑 날짜. status.json은 채널 단위 포인터라 최신 브리핑만 가리킨다."""
    days = [
        match.group(1)
        for match in (BRIEF_NAME_RE.match(child.name) for child in path.parent.glob("*.html"))
        if match
    ]
    return max(days) if days else None


def check_status_json(report: Report, path: Path, profile: dict) -> None:
    status_path = path.parent / profile.get("status_file", "status.json")
    if not status_path.exists():
        report.add("F04", "UNKNOWN", "status.json 없음(이 채널은 상태 파일을 쓰지 않음)")
        return
    newest_day = latest_brief_day(path)
    if newest_day and newest_day != brief_day(path):
        # 과거 브리핑: 상태 파일은 최신 브리핑을 가리키는 것이 정상이다.
        report.add(
            "F04",
            "PASS",
            f"과거 브리핑 — status.json은 최신 브리핑({newest_day}) 기준이라 이 날짜에는 신선도를 따지지 않음",
        )
        return
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        report.add("F04", "FAIL", "status.json 파싱 실패")
        return
    expected_day = brief_day(path)
    actual = str(status.get("date_kst") or "")
    if actual != expected_day:
        report.add(
            "F04",
            "FAIL",
            f"status.json이 최신 브리핑이 아님: date_kst={actual or '없음'} vs {expected_day}",
            [f"archive: {status.get('archive_html_path')}"],
        )
        return
    if status.get("ready") is not True:
        report.add("F04", "FAIL", f"status.json ready={status.get('ready')}")
        return
    report.add("F04", "PASS", f"status.json date_kst {actual}·ready")


def run_gate(
    path: Path,
    profile_path: Path,
    *,
    check_links_live: bool = False,
    check_status: bool = True,
) -> Report:
    profile = _profile(profile_path)
    report = Report(str(path))
    html = path.read_text(encoding="utf-8")
    text = check_file_pair(report, path, profile)
    if text is None:
        text = ""
    check_sections(report, html, profile)
    check_forbidden(report, html, text, profile)
    check_datacut(report, html, path)
    check_conclusion(report, html)
    check_links(report, html, live=check_links_live)
    check_txt_date(report, text, path)
    check_empty_values(report, html)
    if check_status:
        check_status_json(report, path, profile)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="브리핑 발행 검사 게이트")
    parser.add_argument("brief", type=Path, help="브리핑 HTML 경로")
    parser.add_argument("--profile", type=Path, default=None, help="명시 프로필. 없으면 --channel로 시대 프로필을 고른다.")
    parser.add_argument("--channel", default="morning-0600")
    parser.add_argument("--profiles-dir", type=Path, default=PROFILES_DIR)
    parser.add_argument("--check-links", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    if not args.brief.exists():
        print(f"FAIL F00 브리핑 파일 없음: {args.brief}")
        return 1
    profile = args.profile or resolve_profile(brief_day(args.brief), args.channel, args.profiles_dir)
    if profile is None:
        print(f"UNKNOWN F00 이 날짜에 등록된 양식 프로필이 없음: {brief_day(args.brief)} ({args.channel})")
        return 2
    report = run_gate(args.brief, profile, check_links_live=args.check_links)
    payload = report.to_dict()
    for check in payload["checks"]:
        print(f"{check['status']:7} {check['rule']}  {check['message']}")
    print(f"==> {payload['status']} (본문 {payload['content_status']})  ({args.brief})")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"PASS": 0, "FAIL": 1}.get(payload["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
