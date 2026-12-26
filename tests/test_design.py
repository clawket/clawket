"""Replay the transition table in the design. No product code or live sessions."""
from pathlib import Path

text = (Path(__file__).resolve().parents[1] / "docs/v4-session-handoff.md").read_text()
rules = {}
table = text.split("| 현재 | 사건 | 필수 조건 | 다음 |\n", 1)[1].split("\n\n", 1)[0]
for line in table.splitlines()[1:]:
    source, event, required, target = (s.strip() for s in line.strip("|").split("|"))
    for state in source.split("/"):
        if (state, event) in rules:
            raise ValueError(f"ambiguous rule {state}/{event}")
        rules[state, event] = (set(required.split()), target)


def step(state, event, facts):
    rule = rules.get((state, event))
    if rule and rule[0] <= facts:
        return rule[1]
    return None


def check(state, event, facts, expected):
    global count
    got = step(state, event, set(facts.split()))
    if got != expected:
        raise AssertionError(f"{state} {event} [{facts}] -> {got}, expected {expected}")
    count += 1


count = 0

# 1. Admission is distinct from ownership.
admit = "승인 유휴 호스트준비"
check("대기", "예약", admit, "예약됨")
check("대기", "예약", "승인 호스트준비", None)
check("대기", "예약", "승인 유휴", None)
check("대기", "예약", "유휴 호스트준비", None)
check("예약됨", "예약", admit, None)
check("예약됨", "변경", admit, None)

# 2. A launch ticket can be consumed once, by the intended child only.
launch = "예약일치 미발송 승인 예산내 버전일치 호스트준비"
bind = "예약일치 본인확인 승인 예산내 버전일치 호스트준비"
check("예약됨", "기동", launch, "시작 중")
check("시작 중", "기동", launch, None)
check("시작 중", "인수", bind, "실행 중")
check("시작 중", "인수", "예약일치 승인", None)
check("실행 중", "인수", bind, None)

# 3. No partial grants. Every listed fact must matter.
def require_all(state, event, facts, target):
    check(state, event, facts, target)
    for missing in facts.split():
        check(state, event, " ".join(f for f in facts.split() if f != missing), None)


tool = "소유 승인 범위내 효과확인 호스트준비"
require_all("실행 중", "조회", tool, "실행 중")
write = tool + " 미처리 단계허용"
require_all("실행 중", "변경", write, "실행 중")
# A later file may be in the approved task but still locked at this step.
check("실행 중", "변경", tool + " 미처리", None)
advance = "소유 승인 버전일치 단계검증 진전 잔여작업 세션유지"
require_all("실행 중", "단계전환", advance, "실행 중")
check("실행 중", "단계전환", tool, None)
check("실행 중", "반복실패", "소유 동일실패", "일시 정지")
check("실행 중", "반복실패", "동일실패", None)
check("실행 중", "권한확대", tool, None)
check("실행 중", "미분류", tool, None)

# 4. Compaction cannot mint a new writer or replay a mutation.
require_all("실행 중", "압축", "소유 승인", "실행 중")
require_all("실행 중", "재연결", "소유 승인 동일프로세스", "실행 중")
check("실행 중", "분기", tool, None)
check("실행 중", "예약", admit, None)
check("실행 중", "변경", tool, None)

# 5. Quiesce before recording the verified checkpoint.
freeze = "소유 승인 자동인계 잔여작업 진전 예산내"
save = "소유 승인 쓰기종료 부분검증 버전일치 공개가능 저장성공"
require_all("실행 중", "인계요청", freeze, "정리 중")
check("정리 중", "기동", launch, None)
for state in ("정리 중", "인계 중"):
    check(state, "변경", write, None)
    check(state, "압축", "소유 승인", None)

# 6. The old child must be gone before reserving the next one.
rotate = "세대일치 종료확인 버전일치 승인 자동인계 예산내 호스트준비"
check("인계 중", "인수", bind, None)
check("인계 중", "예약", admit, None)
check("예약됨", "교체", rotate, None)
check("시작 중", "교체", rotate, None)
check("실행 중", "교체", rotate, None)

# 7. Interrupt at every stage. Failure to persist a pause cannot authorize work.
active = ("예약됨", "시작 중", "실행 중", "정리 중", "인계 중")
for state in active:
    require_all(state, "중지", "현재실행", "일시 정지")
    require_all(state, "취소", "사용자", "취소됨")
resume = admit + " 사용자 정리확인 재검토 반영대조"
require_all("일시 정지", "재개", resume, "예약됨")
restore = "유휴 사용자 정리확인 원본승인 대상일치 복원승인"
require_all("일시 정지", "복원", restore, "일시 정지")
check("실행 중", "복원", restore, None)
require_all("일시 정지", "보존종료", "유휴 사용자 정리확인 대상일치 보존승인", "취소됨")
check("일시 정지", "보존종료", restore, None)
for event, facts in (("재개", resume), ("기동", launch), ("변경", write)):
    check("취소됨", event, facts, None)
check("일시 정지", "교체", rotate, None)

# Moving a checkpoint neither launches a child nor spends a restart.
move = "승인 유휴 정리확인 반영대조 동일저장소 등록트리 버전일치 현재연결"
require_all("일시 정지", "트리연결", move, "일시 정지")
check("실행 중", "트리연결", move, None)
for state in ("일시 정지", "검토 대기"):
    require_all(state, "문맥조회", "현재연결 등록트리 버전일치 승인 유휴 반영대조 호스트일치", state)
require_all("검증 중", "검토요청", "소유 승인 쓰기종료 최종검증 버전일치 근거저장 수동검토", "검토 대기")
require_all("검토 대기", "검토", "승인 유휴 사용자 버전일치 반영대조", "검증 중")

# 8. Verification is independent of an agent's success message.
finish = "소유 승인 쓰기종료 최종검증 버전일치 리뷰충족 근거저장"
require_all("실행 중", "완료요청", "소유 승인", "검증 중")
require_all("검증 중", "확정", finish, "완료")
check("검증 중", "확정", save, None)
check("실행 중", "확정", finish, None)
check("검증 중", "변경", write, None)
check("검증 중", "중지", "현재실행", "일시 정지")
check("검증 중", "취소", "사용자", "취소됨")
check("완료", "예약", admit, None)

# 9. A revoked approval or a changed checkout between reservation and startup
# invalidates the earlier decision, including on the first run.
check("예약됨", "기동", "예약일치 미발송", None)
check("시작 중", "인수", "예약일치 본인확인 승인", None)
for state, event, base, target in (
    ("예약됨", "기동", launch, "시작 중"),
    ("시작 중", "인수", bind, "실행 중"),
):
    require_all(state, event, base, target)

# 10. Full handoff plus a late approval withdrawal while the old session exits.
check("인계 중", "교체", rotate, None)
check("정리 중", "저장", save, None)
require_all("인계 중", "교체", rotate + " 계속허용", "예약됨")
require_all("정리 중", "저장", save + " 계속허용", "인계 중")
start = [("예약", admit), ("기동", launch), ("인수", bind)]
transfer = [("인계요청", freeze), ("저장", save + " 계속허용"),
            ("교체", rotate + " 계속허용"), *start[1:]]
end = [("완료요청", "소유 승인"), ("확정", finish)]
inline = [("변경", write), ("단계전환", advance)]
for middle in ([], [("압축", "소유 승인")], transfer, transfer * 2, inline, inline + transfer):
    state = "대기"
    for event, facts in start + middle + end:
        state = step(state, event, set(facts.split()))
        if state is None:
            raise AssertionError(f"stuck at {event}")
    if state != "완료":
        raise AssertionError(state)
    count += 1
# Even with every condition present, writes must be confined to the owner.
all_facts = " ".join(sorted(set().union(*(facts for facts, _ in rules.values()))))
states = {"대기", *active, "검토 대기", "검증 중", "일시 정지", "완료", "취소됨"}
for state in states:
    if state != "실행 중":
        check(state, "변경", all_facts, None)
        check(state, "단계전환", all_facts, None)
    if state != "일시 정지":
        check(state, "트리연결", all_facts, None)
    if state not in ("일시 정지", "검토 대기"):
        check(state, "문맥조회", all_facts, None)
    if state != "예약됨":
        check(state, "기동", all_facts, None)
    if state not in ("완료", "취소됨"):
        require_all(state, "취소", "사용자 반영대조" if state == "일시 정지" else "사용자", "취소됨")
for state in ("완료", "취소됨"):
    for event in {key[1] for key in rules}:
        check(state, event, all_facts, None)
print(f"Design regression: {count} checks passed")
