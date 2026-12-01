# 브리핑 검사 게이트 · 판단 채점표

매일 05:30~05:52 KST에 올라오는 아침 브리핑을 **검사하고**, 그 브리핑이 한 판단을 **나중에 실제 종가로 채점**해
그날 브리핑 끝에 붙인다. 06:00에 브리핑을 열면 지난 판단이 맞았는지 같이 보인다.

## 하루에 무슨 일이 일어나나

```
05:30~05:52  브리핑 발행(HTML·음성용 TXT·latest.txt)  ← 외부 발행기
     │  push
     ▼
.github/workflows/brief-scoreboard.yml
  1) 최근 14일 브리핑을 게이트로 검사      (F01~N01, 네트워크 불필요)
  2) 아직 스냅샷이 없는 브리핑에서 주장 추출 → scoreboard/claims/YYYY-MM-DD.json (불변)
  3) 모든 주장을 Yahoo 일봉 확정 종가로 채점 → outcomes.jsonl (append)
  4) scoreboard.json·scoreboard.md 갱신
  5) 그날 브리핑 HTML·TXT와 latest.txt 끝에 '10 판단 채점표' 블록 삽입
     │  commit
     ▼
06:00  사용자가 브리핑을 열면 채점표까지 같이 보인다
```

발행 직후 푸시 트리거가 실패해도 05:55 KST(20:55 UTC) 예약 실행이 한 번 더 돈다.

## 무엇을 채점하나

| 종류 | 뜻 | 채점 방법 |
|---|---|---|
| `CHECK` | "KOSPI 5,100을 방어하는가" 같은 기준값 | 그 세션 종가 vs 기준값 |
| `DIRECTIONAL` | "한국장은 우호적 출발 가능성이 높다" 같은 방향 예측 | 1·5·20세션 수익률(갭은 전일 종가→시가) |

`FACT`(사실 확인), `CONDITIONAL`(조건→대응), `ACTION`(실행 지침)은 가격으로 채점하지 않는다.
브리핑 문장의 다수가 이 셋이라, 이걸 적중률에 섞으면 성적표가 부풀려진다.

## 지키는 선

- **미평가를 0으로 바꾸지 않는다.** 봉이 없으면 `NOT_EVALUABLE`과 이유 코드를 남긴다.
- **미래 정보를 쓰지 않는다.** 진입 세션은 `decision_at` 시각 규칙으로만 정한다. 장 마감 뒤 판단은 다음 세션부터.
- **브리핑이 하지 않은 말을 주장으로 만들지 않는다.** 애매한 문장은 뽑지 않는다.
- **본문 판정과 발행기 문제를 섞지 않는다.** `status.json` 정체(F04)는 브리핑 본문 결함이 아니라 발행 파이프라인 문제로 따로 표시한다.
- **표본 30건 미만이면 비율을 성과라고 부르지 않는다.**

## 명령

```bash
python3 tools/brief_scoreboard.py daily                      # 오늘(14일 창) 전체 순서
python3 tools/brief_scoreboard.py daily --since 2026-11-20   # 구간 지정
python3 tools/brief_scoreboard.py daily --no-inject          # 브리핑 파일은 두고 결과만
python3 tools/brief_scoreboard.py gate <브리핑.html>          # 발행 검사만(0 통과/1 실패/2 미확인)
python3 tools/brief_scoreboard.py extract <브리핑.html>       # 주장 추출만
python3 tools/brief_scoreboard.py strip <브리핑.html> --with-txt  # 붙인 블록 떼기
python3 -m unittest discover -s tests                        # 테스트 51개
```

## 파일 지도

```
tools/brief_scoreboard.py        명령줄(일일 실행·검사·추출·되돌리기)
tools/brief_gate.py              발행 전 게이트 얇은 껍데기(종료 코드 0/1/2)
tools/profiles/                  양식 시대별 프로필(index.json이 날짜로 고른다)
scoreboard/gate.py               검사 규칙 F01~N01
scoreboard/extract.py            브리핑 → 주장 스냅샷
scoreboard/claim.py              claim_id(무엇을 말했는지의 해시)·규격 검사
scoreboard/prices.py             일봉 소스·캐시(확정 종가만)
scoreboard/score.py              세션 선택·수익률·벤치마크·미평가 처리
scoreboard/report.py             표·카드·음성 문장
scoreboard/inject.py             HTML·TXT 블록 삽입/제거(멱등)
scoreboard/pipeline.py           하루 순서 전체
market-briefs/morning-0600/scoreboard/   결과가 쌓이는 곳(README 있음)
tests/                           단위·통합 테스트 51개
```

## 양식이 바뀌면

`tools/profiles/index.json`의 시대 구간에 프로필을 추가한다. 등록되지 않은 날짜는 **실패가 아니라 미확인**이다
(양식 변화를 결함으로 오판하지 않기 위해서). 2026-12-02부터는 맨 끝에 붙는 `10 판단 채점표` 섹션을
`allowed_extra_sections`에 넣어 두었다.

## 지금 확인된 것 (2026-12-02 기준)

- 최근 브리핑 13건(11-19~12-02) 중 주장이 추출된 날: 11-19·20·21·22·23(기준값 4건씩), 11-24·12-02(방향 3건).
- 2026-12-02 첫 실행 채점: 기준값 20건 중 5건 적중, 방향 2건 중 2건 적중, 대기 4건(오늘 주장).
- 11-25 이후 브리핑에는 `가격 기준` 행이 없고 핵심 결론도 조건·확인 지침이라, 새 기준값 주장이 생기지 않는다.
  → 채점표가 비는 진짜 이유는 채점기가 아니라 **브리핑 양식**이다(발행기에 claim 한 줄을 넣게 하는 것이 다음 단계).
- `status.json`은 2026-09-04 값에 멈춰 있다(발행기 갱신 누락). 게이트가 F04로 잡아 표시만 한다.
- `DATA CUT` 표기가 빠진 브리핑이 있다(11-28·29·30·12-02). 채점표에도 "기준 시각 표기 문제"로 보인다.
