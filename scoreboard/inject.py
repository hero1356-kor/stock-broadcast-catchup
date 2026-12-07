"""채점표를 브리핑 HTML과 음성용 TXT에 넣는다.

원칙
- 발행된 브리핑의 기존 내용은 한 글자도 고치지 않는다. 끝에 한 블록만 덧붙인다.
- 블록은 표식으로 감싸 재실행해도 두 번 붙지 않는다(멱등). `strip_*`으로 언제든 원본으로 되돌린다.
- `ready/YYYY-MM-DD.txt`는 건드리지 않는다. 발행된 원본을 그대로 남겨 두면 나중에 대조할 수 있고,
  그 파일을 읽는 쪽(있다면)의 형식을 바꾸지 않는다.
- 채점표는 HTML에만 붙인다. 음성용 TXT(`latest.txt`, `YYYY-MM-DD-HHMM.txt`)는 듣는 분량이라 짧아야 하므로
  붙이지 않는다(2026-12-08 사용자 지시). `inject_txt`는 예전 동작이 필요할 때만 쓰고, `strip_txt`로 걷어 낸다.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

HTML_BEGIN = "<!-- BRIEF-SCOREBOARD:BEGIN -->"
HTML_END = "<!-- BRIEF-SCOREBOARD:END -->"
VOICE_ANCHOR = "판단 채점표입니다."

RULE_LABEL = {
    "F01": "본문 파일 크기",
    "F02": "음성용 텍스트",
    "F03": "파일명 규칙",
    "F04": "상태 파일(status.json) 갱신",
    "S01": "필수 섹션 순서",
    "S02": "금지 문자열",
    "S03": "기준 시각(DATA CUT) 표기",
    "S04": "핵심 결론 블록",
    "L01": "링크 주소 형식",
    "L02": "링크 생존",
    "T01": "음성용 텍스트 날짜",
    "T02": "음성용 텍스트 시각",
    "C01": "수익 보장 표현",
    "N01": "확인 불가 표기",
    "F00": "브리핑 파일",
}



class InjectionError(RuntimeError):
    """브리핑 파일 구조를 알아볼 수 없어 붙이지 못했을 때. 원본은 그대로 둔다."""


def _esc(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def render_html_block(report: dict[str, Any], *, generated_at: str) -> str:
    latest = (report.get("gates") or {}).get("latest") or {}
    content = latest.get("content_status") or latest.get("status") or "미확인"
    fails = [
        check for check in latest.get("checks", []) if check.get("status") == "FAIL" and check.get("rule") != "F04"
    ]
    house = [check for check in latest.get("checks", []) if check.get("rule") == "F04" and check.get("status") == "FAIL"]
    check_summary = (report.get("summary") or {}).get("CHECK") or {}
    dir_summary = (report.get("summary") or {}).get("DIRECTIONAL") or {}

    status_line = "본문 검사 통과" if content == "PASS" else "본문 검사에서 걸린 항목 있음"
    if fails:
        status_line += ": " + ", ".join(RULE_LABEL.get(check["rule"], check["rule"]) for check in fails[:3])
    if house:
        status_line += " · status.json은 발행기 쪽에서 갱신되지 않음"

    parts: list[str] = [f'<section class="section scoreboard" id="brief-scoreboard">']
    parts.append('  <div class="section-head"><h2>10 판단 채점표</h2></div>')
    parts.append(
        f'  <p class="lede">{_esc(status_line)}. '
        f"기준값 채점 {check_summary.get('graded', 0)}건 중 적중 {check_summary.get('hit', 0)}건, "
        f"방향 예측 채점 {dir_summary.get('graded', 0)}건 중 적중 {dir_summary.get('hit', 0)}건. "
        f"({_esc(generated_at)} 자동 채점)</p>"
    )
    parts.append('  <div style="border-top:1px solid var(--line,#d8d6ce);margin-top:6px">')
    try:
        from .report import summary_cards
    except ImportError:  # 스크립트 실행
        from report import summary_cards

    for card in summary_cards(report):
        verdict = card["verdict"]
        good = verdict == "적중" or (verdict.endswith("방어") and not verdict.startswith("0/"))
        colour = "var(--burgundy,#8C1D2C)" if good else "var(--muted,#6b6b63)"
        parts.append(
            '    <div style="padding:11px 0;border-bottom:1px solid var(--line,#d8d6ce)">'
            f'<div style="font-family:var(--sans,sans-serif);font-size:11px;letter-spacing:.06em;color:{colour}">'
            f"{_esc(card['date'][5:])} · {_esc(card['tag'])} · {_esc(verdict)}</div>"
            f'<div style="font-size:14px;line-height:1.65;margin-top:3px">{_esc(card['text'])}</div>'
            "</div>"
        )
    parts.append("  </div>")

    note = (
        f"채점 완료 {report.get('graded_total', 0)}건. "
        "시세는 Yahoo 일봉의 확정 종가만 쓰고, 봉이 없으면 0으로 바꾸지 않고 미평가로 남깁니다. "
        "표본 30건 미만에서는 이 비율을 성과로 부르지 않습니다."
    )
    if (report.get("summary") or {}).get("CHECK", {}).get("total") == 0:
        note += " 이 브리핑에는 가격 기준 행이 없어 새 기준값 주장이 없습니다."
    parts.append(
        '  <p style="font-family:var(--sans,sans-serif);font-size:11px;line-height:1.7;'
        f'color:var(--muted,#6b6b63);margin:12px 0 0">{_esc(note)}</p>'
    )
    parts.append("</section>")
    return "\n".join(parts)


def render_voice_block(report: dict[str, Any], *, generated_at: str) -> str:
    try:
        from .report import render_voice
    except ImportError:  # 스크립트 실행
        from report import render_voice

    voice = render_voice(report)
    return (
        f"{VOICE_ANCHOR} {voice} "
        f"(자동 채점, {generated_at} 기준. 시세는 참고용 일봉 확정 종가입니다.)"
    )


def _insert_before_footer(html: str, block: str) -> tuple[str, str]:
    marker = re.search(r"<footer\b", html)
    if marker:
        return html[: marker.start()] + block + "\n" + html[marker.start() :], "footer"
    marker = re.search(r"</body>", html)
    if marker:
        return html[: marker.start()] + block + "\n" + html[marker.start() :], "body"
    raise InjectionError("브리핑 HTML에 <footer>도 </body>도 없어 넣을 자리를 찾지 못했습니다.")


def inject_html(path: Path, block: str) -> bool:
    """채점표 섹션을 넣는다. 이미 있으면 교체한다. 바뀌면 True."""
    html = path.read_text(encoding="utf-8")
    wrapped = f"{HTML_BEGIN}\n{block}\n{HTML_END}"
    if HTML_BEGIN in html and HTML_END in html:
        start = html.index(HTML_BEGIN)
        end = html.index(HTML_END) + len(HTML_END)
        updated = html[:start] + wrapped + html[end:]
    else:
        updated, _ = _insert_before_footer(html, wrapped)
    if updated == html:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def strip_html(path: Path) -> bool:
    html = path.read_text(encoding="utf-8")
    if HTML_BEGIN not in html or HTML_END not in html:
        return False
    start = html.index(HTML_BEGIN)
    end = html.index(HTML_END) + len(HTML_END)
    head, tail = html[:start], html[end:]
    # 붙일 때 넣은 줄바꿈 하나를 같이 걷어내 원본과 똑같이 되돌린다.
    if head.endswith("\n") and tail.startswith("\n"):
        tail = tail[1:]
    path.write_text(head + tail, encoding="utf-8")
    return True


def inject_txt(path: Path, block: str) -> bool:
    """음성용 텍스트 끝에 채점표를 붙인다. 이미 있으면 그 부분만 교체한다."""
    text = path.read_text(encoding="utf-8")
    anchor = text.find(VOICE_ANCHOR)
    body = text if anchor < 0 else text[:anchor]
    body = body.rstrip() + "\n\n"
    updated = body + block.strip() + "\n"
    if updated == text:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def strip_txt(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    anchor = text.find(VOICE_ANCHOR)
    if anchor < 0:
        return False
    path.write_text(text[:anchor].rstrip() + "\n", encoding="utf-8")
    return True
