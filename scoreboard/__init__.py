"""브리핑 게이트 + 판단 채점기 (표준 라이브러리만 사용).

구성
  gate     발행된 브리핑의 형식·수치·링크 검사 (F01~N01)
  extract  브리핑 HTML → 판단 스냅샷(claims)
  prices   일봉 시세 소스(Yahoo chart)와 캐시
  score    claim 사후 채점 (미평가를 0으로 바꾸지 않는다)
  report   결과를 사람이 읽는 표로
  inject   채점표를 브리핑 HTML·음성용 TXT에 넣고/되돌린다
  pipeline 하루 한 번 도는 전체 순서
"""

__all__ = ["gate", "extract", "prices", "score", "report", "inject", "pipeline"]
