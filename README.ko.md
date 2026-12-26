# Clawket v4

[English](README.md) · [데이터 경계](PRIVACY.md)

한 프로젝트에서 한 실행기만 파일을 변경합니다. Claude Code 또는 Codex가 한 세션에서 관련 단계를 처리하거나, 검증한 지점에서 새 세션으로 넘길 수 있습니다. 일반 터미널, cmux, Orca에서 같은 명령을 사용합니다. 기존 창에 키를 보내지 않습니다.
## 대화형 세션 기록

[저장과 공유 범위](PRIVACY.md#interactive-checkpoints)를 확인한 뒤 Git 브랜치에서
아래 경로를 설치된 플러그인 경로로 바꿔 실행한다. 신뢰한 시작 훅이 실행되어야
등록된다. 상태 확인과 검사 결과 저장 방법은 manage 스킬에 있다.
호스트 도구와 권한은 그대로 유지되며 관리 작업의 실행 제한은 적용되지 않는다.

```sh
python3 -I -B /path/to/plugin/clawket/interactive.py launch codex
python3 -I -B /path/to/plugin/clawket/interactive.py launch claude
```


## 준비

macOS 또는 Linux, Python 3.11 이상, 인증된 호스트 CLI가 필요합니다. 이 문서가 있는 디렉터리에서 실행합니다. 별도 데몬이나 웹 서버는 필요 없습니다. 실제 모델을 호출하면 호스트의 사용 한도나 API 비용이 발생합니다.

아래 예시를 작업 JSON 파일에 넣고 프로젝트와 검사 파일의 경로를 실제 절대 경로로 바꾸세요. 호스트는 `codex`와 `claude` 중 선택합니다.

```json
{
  "root": "/absolute/project",
  "host": "codex",
  "mode": "tools",
  "goal": "영어 인사말 파일을 만든다",
  "history": {
    "title": "영어 인사말",
    "goal": "예제에 사용할 한 줄 인사말 준비",
    "milestones": ["인사말과 마지막 줄바꿈 검증"]
  },
  "read": [],
  "write": ["greeting.txt"],
  "steps": [
    {"goal": "Hello 뒤에 줄바꿈 하나를 넣는다", "check": "/absolute/check.py"}
  ],
  "max_restarts": 0
}
```

검사는 프로젝트 밖에서 보관하는 신뢰할 수 있는 Python 파일입니다. 제안된 파일 전체를 표준 입력으로 받아 통과하면 PASS만 출력하고 정상 종료합니다.

```python
import json, sys
if json.load(sys.stdin)["greeting.txt"] == "Hello\n":
    print("PASS")
```

검사 파일은 사용자의 권한으로 실행됩니다. 내용을 직접 검토하고 모델이 만든 코드를 검사기에서 실행하지 마세요. 호스트가 목록의 모든 파일을 요청할 수 있으므로 비밀과 무관한 자료를 제외하세요.

코드 작업에는 `"mode": "tools"`를 권합니다. 첫 요청은 파일 경로만 알려 줍니다. 호스트는 검색, 부분 읽기, 초안 편집, 검증 도구를 사용합니다. 검사가 실패하면 PASS를 출력하지 않고 정상 종료해야 같은 세션에서 다시 수정할 수 있습니다. 검사기가 비정상 종료하면 작업이 멈춥니다. 모델은 `model`로 지정할 수 있습니다. `mode`를 생략하면 `proposal`로 실행해 파일 전체를 전달하고 도구 없이 변경안을 받습니다.

두 저장소에 걸친 작업이라면 기존 `root`를 유지하고 `"roots": {"ui": "/absolute/ui"}`를 추가합니다. 추가 저장소는 읽기·쓰기 목록과 검사 입력에서 `"@ui/view.py"`처럼 표기합니다. 각 저장소에 대상 파일이 있어야 하며 디렉터리가 서로 겹치면 안 됩니다. 검사 파일과 데이터 디렉터리는 모든 대상 밖에 둡니다. 실행기는 양쪽 실행권을 한 번에 확보합니다. 양쪽 경로에서 상태 조회와 취소가 가능하며 파일 교체는 파일별로 이뤄집니다.

### 단계와 세션을 나누는 방법

짧은 작업은 위 예시처럼 한 단계로 충분합니다. 순서가 중요하다면 위 예시의 `goal`, `history`, `write`, `steps`를 아래 내용으로 바꾸세요. 한 세션에서 골격 검사를 통과한 뒤에만 스타일 파일을 수정합니다.

```json
{
  "goal": "골격을 맞춘 뒤 스타일을 적용한다",
  "history": {
    "title": "골격과 스타일",
    "goal": "기준 화면에 맞춰 레이아웃 정렬",
    "milestones": ["골격 간격 검증", "골격에 맞춘 스타일 검증"]
  },
  "write": ["frame.json", "style.json"],
  "steps": [
    {"goal": "골격을 맞춘다", "write": ["frame.json"], "check": "/absolute/frame.py",
     "handoff": false, "note": {"decision": "8px 간격 유지", "reason": "기준 화면과 정렬"}},
    {"goal": "스타일을 적용한다", "write": ["style.json"], "check": "/absolute/style.py"}
  ]
}
```

- 단계별 `write`는 모두 지정하거나 모두 생략합니다. 지정하면 각 목록은 전체 `write`의 비어 있지 않은 부분집합이어야 합니다. 생략하면 기존처럼 매 단계에서 전체 목록을 허용합니다. 읽기 범위는 그대로입니다.
- `tools`에서 다음 단계가 있을 때 `"handoff": false`를 쓰면 `verify`가 통과할 때 다음 지시와 수정 범위를 돌려줍니다. 실행기는 이 묶음을 호스트 종료 후 함께 반영합니다. 중간에 멈추면 묶음의 첫 단계부터 다시 시작합니다. `proposal`은 항상 한 세션에 한 단계입니다.
- 다음 단계에는 직전 목표 일부, 검사·입력 지문과 선택한 `note`만 인계합니다. 메모는 `decision`, `reason`, 선택적인 `pending`을 각각 한 줄 240자까지 받습니다. 작업 중 결정이 생긴다면 같은 형식의 JSON을 담을 승인 파일의 상대 경로를 `note`로 지정할 수 있습니다.

### 실패 원인과 선택적 화면 증빙

검사에서 실패한 경우 정상 종료하면서 아래처럼 한 줄을 출력하면 해당 규칙을 고칠 수 있는 정보가 전달됩니다. 규칙·단위에는 공개 가능한 짧은 영문 식별자, 경로에는 승인한 파일명, 값에는 숫자나 참거짓만 넣습니다. 일반 로그는 전달하지 않습니다.

```json
{"status":"FAIL","rule":"spacing","path":"frame.json","line":2,"expected":8,"actual":4,"unit":"px"}
```

같은 실패 초안을 그대로 재검증하거나 같은 단계에서 동일 검사·규칙·경로가 세 번 실패하면 `repeated_failure`로 멈춥니다. 원인을 확인한 뒤 재개하세요. 이전 단계의 조건도 매번 다시 검사하므로 일시적인 편집 제한은 단계별 `write`에 둡니다.

화면이 필요한 `tools` 단계에만 `"evidence": {"script": "/absolute/studio.py", "image": true}`를 추가하세요. 프로젝트 밖의 신뢰한 스크립트가 모든 누적 검사 통과 후 같은 후보 JSON을 받아 `{"metrics": {"error": 2, "gap_px": 8}}`처럼 출력합니다. 측정값은 1~24개의 숫자 또는 참거짓입니다. `image`에 동의한 경우에만 `png` 필드에 Base64 PNG 하나를 넣을 수 있습니다. 인터레이스 없는 8비트 회색조·RGB(알파 채널 선택), 최대 512 KiB, 가로·세로 각 2048픽셀까지 지원합니다. 승인하지 않은 영역과 메타데이터는 미리 제거하세요. 결과는 호스트에 전송되며 필수 검사를 대체하지 않습니다.


## 한 목표를 여러 PR로 이어가기

일반 개발 세션이 전용 Git 워크트리를 준비하고 처음 작업에 `"worktrees": true`를 넣습니다. [보관 및 공유 범위](PRIVACY.md)를 확인하고 기존 plan과 run 절차로 승인합니다. 중간 PR의 마지막 단계에 `"pause": true`를 넣으면 자동 교체 횟수가 남아도 반영 후 멈춥니다. 이 단계에서는 `handoff: false`를 쓰지 않습니다. 같은 트리에서 세션만 교체할 수도 있습니다. 경로를 고정한 기존 위임으로 이 기능을 켤 수 없습니다.

최초 예약 후 작업과 검사 파일을 없애도 됩니다. 기존 트리를 지우기 전에 미추적 파일을 포함한 승인 입력을 별도로 보존하세요. 같은 로컬 저장소의 다음 트리에 해당 입력이 정확히 있어야 합니다. 공통 Git 디렉터리와 추가 프로젝트 경로는 유지합니다. 허가받은 Git·PR 작업과 연결은 개발 세션이 처리합니다. Clawket은 파일을 옮기거나 PR을 만들지 않습니다.

```sh
python3 -m clawket handoff JOB_ID
python3 -m clawket bind JOB_ID /absolute/next --binding 1 --pr 41
python3 -m clawket plan --job JOB_ID
python3 -m clawket resume --job JOB_ID --approve DIGEST
```

예시에서 1은 현재 연결 번호, 41은 이전 트리의 PR 번호입니다. 경로를 빼면 최종 PR을 포함해 현재 트리의 PR만 기록합니다. 번호를 모르면 `--pr`를 생략합니다. 트리 변경은 실행과 복구가 남지 않은 일시 정지 상태에서만 가능합니다. 연결만으로 실행하거나 예산을 쓰지 않습니다. 거부되면 `handoff JOB_ID`와 실제 파일을 대조합니다. 재개 승인은 새 지문을 사용합니다. 수동 검토 시 결과를 확인하고 `plan --job JOB_ID`를 다시 실행한 뒤 승인할 때만 `review --job JOB_ID --approve DIGEST`를 실행합니다.

설치된 훅이 신뢰된 환경에서는 일시 정지 또는 검토 대기 중 선택한 Claude Code나 Codex로 전용 루트에서 새 대화를 열면 짧은 문맥이 자동으로 들어갑니다. 따로 복사하거나 복원할 필요가 없습니다. 무관한 대화는 다른 트리에서 시작하세요. 브랜치나 입력이 달라졌거나 실행 중이거나 훅이 비활성 상태라면 문맥을 전달하지 않습니다. Clawket은 훅 신뢰 설정을 바꾸지 않습니다.

## 실행과 검토

```sh
python3 -m clawket plan /absolute/task.json
python3 -m clawket run /absolute/task.json --approve DIGEST
python3 -m clawket status /absolute/project --brief
```

계획을 확인하고 출력된 approval 값을 DIGEST 자리에 사용하세요. 각 단계는 실제 변경이 있고 이전 검사까지 모두 통과해야 합니다. `max_restarts`는 새 세션으로 자동 교체한 횟수만 차감합니다. 기본값은 0이며 재개해도 이미 쓴 횟수는 복원되지 않습니다.

함께 검증할 수 있는 작은 변경은 한 단계로 묶으세요. 새 세션을 여는 비용이 더 클 수 있고 제공자 캐시가 초기화된다는 보장도 없습니다. status의 `reported_usage.input`은 캐시 입력을 포함합니다. `cached`를 다시 더하지 마세요. 중단된 호출이나 호스트가 수치를 제공하지 않은 호출은 집계가 불완전할 수 있습니다.

- `status /absolute/project --brief`로 현재 단계, 중단 지점과 합계를 봅니다. `--sessions`를 쓰면 세션별 시작 시각(UTC), 경과 초, 도구 호출, 사용량과 결과도 표시합니다. 두 옵션을 모두 생략하면 전체 이벤트를 봅니다.
- 실패한 시도의 사용량도 보고된 만큼 합산합니다. 수동 리뷰는 모델 호출 수에서 제외합니다. `missing_reports`는 진행 중인 시도를 포함해 항목별 누락 횟수를 셉니다. 모든 시도에 입력과 캐시 수치가 있을 때만 전체 `uncached_input`을 표시합니다.
- `model`은 요청한 모델이며 호스트 기본값을 쓰면 null입니다. 토큰 수로 남은 구독 한도를 계산하지 않습니다.
- `metrics.prefilter`는 후보 검증 중 사전 검사에서 반려된 비율입니다. `convergence`는 같은 단계에서 같은 조건으로 측정한 연속 오차 중 감소한 비율입니다. 숫자 실패의 기대값 대비 절대 오차 또는 증빙의 `metrics.error`를 사용합니다. `tokens_to_pass`는 완료된 작업에서 실패를 포함한 모든 시도의 입력과 출력 합입니다. 비교 대상이 없거나 해당 사용량이 누락되면 `null`로 표시합니다.

### 이전 작업 조회

`clawket:manage`는 새 작업을 준비할 때 짧은 이력 문구를 제안합니다. 승인하기 전에 `history`에 저장할 내용을 확인하세요. 한 줄로 작성하며 제목은 최대 120자, 짧은 목표는 320자입니다. 선택 사항인 `milestones`는 단계마다 한 개씩 최대 160자로 작성합니다. 이 블록을 빼면 이력용 문구를 저장하지 않습니다. [데이터 보관 범위](PRIVACY.md)를 확인하세요.

```sh
python3 -m clawket history /absolute/project
python3 -m clawket history /absolute/project --job JOB_ID
python3 -m clawket history /absolute/project --before JOB_ID --limit 10
python3 -m clawket history --all
```

기본값은 현재 디렉터리의 최근 작업 10건입니다. 기본 프로젝트나 연결한 프로젝트 경로를 지정할 수 있습니다. 결과는 최신순 JSON 배열입니다. 한 번에 1~100건을 조회하고, 마지막 ID를 `--before`에 지정하면 다음 목록을 볼 수 있습니다. `--job`으로 한 건을 선택하면 반영한 단계별 설명과 세션별 사용량을 확인할 수 있습니다.

결과 요약은 실제로 반영한 단계와 검토 상태를 기준으로 표시합니다. 파일 교체가 중단된 경우에는 `status`로 상태를 확인하세요. 이력 조회에는 모델 호출이 필요하지 않습니다. 새 세션에 이력을 자동으로 주입하지 않습니다. `--all`은 같은 로컬 데이터베이스를 쓰는 모든 계정의 프로젝트를 포함합니다.

### 범위를 미리 승인하기

이미 합의한 일을 에이전트가 여러 작업으로 준비할 때는 계획마다 승인하는 대신 위임 범위를 한 번 승인할 수 있습니다. 에이전트는 그 범위 안의 작업만 시작하고 재개합니다.

```json
{
  "root": "/absolute/project",
  "goal": "Add the greeting screen",
  "hosts": ["claude"],
  "write": ["src/greeting/"],
  "read": ["src/shared/"],
  "required": ["src/greeting/view.tsx"],
  "checks": ["/absolute/check.py"],
  "review": "/absolute/review.py",
  "max_runs": 3,
  "max_restarts": 2,
  "expires_hours": 24
}
```

```sh
python3 -m clawket delegate /absolute/grant.json
python3 -m clawket delegate /absolute/grant.json --approve DIGEST
python3 -m clawket run /absolute/task.json --delegated ID
python3 -m clawket revoke /absolute/project ID
```

첫 명령은 조건만 보여 줍니다. `/`로 끝나는 항목은 폴더 전체, 나머지는 파일 하나입니다. 쓰기 경로는 읽을 수도 있습니다. 실행기는 시작할 때마다 저장한 조건과 대조합니다. 범위를 벗어난 작업, 내용이 바뀐 검사, 만료됐거나 횟수를 다 쓴 위임은 모델을 실행하기 전에 거절합니다. 시작과 재개는 각각 한 번으로 셉니다. 만료와 철회는 새 시작을 막습니다. 실행 중인 작업은 `cancel`로 멈춥니다. 같은 승인을 두 번 등록할 수 없습니다.

위임한 작업은 `required`의 파일을 모두 포함해야 합니다. 마지막 단계에서는 작업에 적지 않은 것까지 합의한 `checks`를 모두 실행하고 `review` 스크립트도 통과해야 합니다. 그래서 수동 검토 없이 완료됩니다. 검사는 작업에 적힌 파일만 받으므로 검사에 필요한 파일은 모두 `required`에 적으세요. 단계의 `evidence`에 쓸 스크립트는 별도 `"evidence"` 배열에 적습니다. `"allow": ["backup", "history", "image"]`에는 허용할 선택 기능만, `"models"`에는 허용할 모델만 적으세요. 복구와 `resolve`, 수동 `review`는 항상 사람이 합니다.

실행 직전에 계획을 확인하는 단계는 없어집니다. Clawket은 범위를 검사할 뿐 의도를 판단하지 않으며 터미널에서 누가 승인했는지 구분하지 못합니다. 합의한 조건 그대로 등록할 것으로 믿는 에이전트에만 맡기세요.

### cmux에서 실행하기

`run`이나 `resume`에 `--terminal cmux`를 붙이면 포커스를 옮기지 않고 새 워크스페이스 하나를 엽니다. 모든 후속 세션은 그 안에서 순서대로 실행합니다.

```sh
python3 -m clawket run /absolute/task.json --approve DIGEST --terminal cmux
python3 -m clawket status /absolute/project
```

반환되는 작업 ID는 실행권을 확보했다는 뜻입니다. 종료 여부는 status에서 확인하세요. 호출한 터미널의 CLI 경로를 고정하고 새 창의 워크스페이스·터미널 ID와 호스트 프로필 경로, 주요 인증 환경 설정을 대조합니다. 로그인된 계정 자체의 신원은 확인하지 않습니다. cmux 응답이 불명확하면 자동 재시도하지 않습니다. 새 창과 작업 상태를 먼저 확인하세요. Orca나 일반 터미널에서는 해당 창에서 옵션 없이 실행합니다.

### 중지와 재개

- `review` 상태에서는 실제 변경을 확인한 뒤 plan을 다시 실행합니다. 승인할 때만 `python3 -m clawket review /absolute/task.json --approve NEW_DIGEST`를 실행합니다. 작업 JSON에 별도의 신뢰할 수 있는 검사 파일을 `review`로 지정하면 최종 반영 전에 해당 검사를 수행합니다. 저장소에서 요구하는 독립 리뷰는 그대로 유지합니다.
- `paused` 상태에서는 원인을 확인하고 새 계획을 검토한 뒤 run 대신 resume을 실행합니다. 관련 파일이 바뀌면 이전 검증을 무효화합니다. 정책을 변경하려면 기존 작업을 취소하고 새로 시작합니다.
- `python3 -m clawket cancel /absolute/project JOB_ID`로 중지를 요청합니다. status의 id가 작업 ID입니다. 이미 반영한 파일은 유지합니다.
- 비정상 종료 후 기존 실행기와 자식이 모두 종료됐고 변경 파일도 확인했다면 `python3 -m clawket recover /absolute/project JOB_ID --confirm-stopped`를 실행합니다. 복구는 새 세션을 시작하지 않습니다.

### 일부 파일만 반영된 경우

기본 설정은 파일 지문만 남깁니다. 복원이 필요하면 작업 JSON의 최상위에 `"backup": true`를 설정한 뒤 승인하세요. 실행기는 변경 대상의 원본을 비공개 데이터 디렉터리에 잠시 보관합니다. 정상 반영 또는 명시적 해결 후 사본을 지웁니다.

`status`에 `publication`이 남아 있으면 파일별 상태를 확인하세요. `original`은 원본과 같고 `applied`는 실행기가 반영한 파일입니다. 외부 변경(`conflict`)이나 읽기 실패(`unreadable`)가 있으면 복원하지 않습니다. 강제 종료 뒤에는 먼저 `recover`를 실행합니다.

```sh
python3 -m clawket resolve /absolute/project JOB_ID --restore
python3 -m clawket resolve /absolute/project JOB_ID --restore --approve DIGEST
```

첫 명령은 복원할 차이와 승인값만 출력합니다. 원본 보관에 동의했고 대상을 확인한 경우에만 두 번째 명령을 실행하세요. 일치하는 변경만 복원하며 이번 반영에서 새로 만든 파일은 제거합니다. 이후 계획을 확인하고 재개할 수 있습니다. 원본 사본이 없거나 현재 상태를 유지하려면 필요한 내용을 직접 보존한 뒤 두 명령 모두에서 `--restore`를 `--keep`으로 바꾸세요. 해당 선택의 새 승인값을 사용하면 파일을 그대로 두고 작업을 취소하며 사본을 지웁니다.

## 설치와 제한

**v4.2에서 업데이트**해도 기존 작업과 위임은 유지됩니다. 이전 버전은 SQLite 워크트리 작업을 재개할 수 없습니다. 해당 작업을 마친 뒤 별도 프로필에 검증한 v4.2.0 마켓플레이스 ZIP을 설치해 되돌리세요.

**v4.0에서 업데이트하면** 이전 작업의 실행 기록은 유지되며 저장하지 않았던 제목과 목표는 비어 있습니다. 버전을 바꾸기 전에 진행 중인 작업을 마무리하세요. `history`가 있는 작업을 재개하거나 검토하려면 v4.1 이상이 필요합니다. 위임은 v4.2부터 사용할 수 있으며 이전 버전은 저장된 위임을 무시합니다.

새로 설치할 때는 사용할 호스트에 해당하는 두 줄만 실행하세요. 실행기만 사용하는 경우 플러그인을 설치할 필요가 없습니다.

```sh
claude plugin marketplace add clawket/clawket
claude plugin install clawket@clawket

codex plugin marketplace add clawket/clawket
codex plugin add clawket@clawket
```

**Claude Code에서 v3를 업데이트하면 기존 보드와 데몬 플러그인이 교체됩니다.** 진행 중인 작업을 마치고 이전 세션을 닫은 뒤 v3 데이터베이스를 백업하세요. 기존 CLI가 있다면 `clawket daemon stop`으로 데몬을 종료하세요. `claude plugin marketplace update clawket`과 `claude plugin update clawket@clawket`을 차례로 실행하고 새 세션을 여세요. v4는 [별도 데이터베이스](PRIVACY.md)를 사용하며 v3 기록을 가져오거나 실행하지 않습니다. 이전 버전이 필요하면 별도 프로필에 [v3.3.0 소스](https://github.com/clawket/clawket/tree/v3.3.0)를 로컬 마켓플레이스로 설치하세요. 같은 프로젝트에 두 버전을 동시에 실행하지 마세요.

특정 버전만 사용하려면 [릴리스](https://github.com/clawket/clawket/releases)에서 마켓플레이스 ZIP과 `provenance.json`, `SHA256SUMS`를 받아 `shasum -a 256 -c SHA256SUMS`로 확인한 뒤 압축을 푸세요. 위 명령의 `clawket/clawket`을 압축을 푼 마켓플레이스의 절대 경로로 바꾸고 해당 디렉터리를 유지하세요. 실행기는 그 안의 `plugins/clawket`에 있습니다. 소스에서는 `python3 tools/package.py /absolute/new-market`으로 만들 수 있습니다. `clawket-v4` 마켓플레이스의 시험판을 설치했다면 스킬이 중복되지 않도록 먼저 제거하세요.

설치 후 호스트에서 새 세션을 열고 `clawket:manage` 스킬로 목표, 수정할 파일, 보존할 동작과 완료 검사를 설명하세요. 생성된 작업과 검사 파일을 검토하고 승인할 때만 실행 명령을 사용하세요. 과거 이력 목록은 자동으로 주입하지 않습니다. 워크트리 인계를 승인한 전용 경로에서는 관리 스킬 호출 없이도 현재 작업의 요약이 전달될 수 있습니다. 상태 출력에 로컬 식별자가 남으니 공개할 때는 제거하세요.

Claude는 내장 도구를 끄고 실행 전 훅을 적용합니다. Codex 자식은 사용자 플러그인을 끄고 읽기 전용 모드와 도구 제한을 사용합니다. Clawket은 매 도구 호출마다 실행권과 입력 버전, 작업 범위를 확인합니다. 호스트 종료 후 검증한 변경만 실행기가 반영합니다. 기존 대화나 다른 세션을 통제하지 않습니다.

최대 128개 UTF-8 일반 파일, 파일당 256 KiB, 총 1 MiB까지 지원합니다. 삭제, 숨김 경로, 링크, 제어 파일, 디렉터리 생성은 지원하지 않습니다. 승인 범위를 벗어난 제안은 전체를 거절합니다. 파일 교체는 개별 파일 단위로 원자적이므로 여러 파일을 쓰다 중단되면 실제 변경을 확인하세요. 같은 데이터 디렉터리를 사용하고 외부 편집기가 동시에 변경하지 않는 작업 공간에서 실행하세요.
