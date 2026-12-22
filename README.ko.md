# Clawket v4 개발판

[English](README.md) · [데이터 경계](PRIVACY.md)

한 프로젝트에서 한 실행기만 파일을 변경합니다. 단계마다 Claude Code 또는 Codex를 새 프로세스로 시작하고, 승인한 파일과 현재 단계의 목표만 전달합니다. 다음 단계는 이전 검사가 통과한 결과에서 시작합니다. 일반 터미널, cmux, Orca 안에서 같은 명령을 사용합니다. 기존 창에 키를 보내지 않습니다.

## 준비

macOS 또는 Linux, Python 3.11 이상, 인증된 호스트 CLI가 필요합니다. 이 문서가 있는 디렉터리에서 실행합니다. 별도 데몬이나 웹 서버는 필요 없습니다. 실제 모델을 호출하면 호스트의 사용 한도나 API 비용이 발생합니다.

아래 예시를 작업 JSON 파일에 넣고 프로젝트와 검사 파일의 경로를 실제 절대 경로로 바꾸세요. 호스트는 `codex`와 `claude` 중 선택합니다.

```json
{
  "root": "/absolute/project",
  "host": "codex",
  "mode": "tools",
  "goal": "영어 인사말 파일을 만든다",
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

## 실행과 검토

```sh
python3 -m clawket plan /absolute/task.json
python3 -m clawket run /absolute/task.json --approve DIGEST
python3 -m clawket status /absolute/project
```

계획을 확인하고 출력된 approval 값을 DIGEST 자리에 사용하세요. 각 단계는 실제 변경이 있고 이전 검사까지 모두 통과해야 파일에 반영됩니다. 세 단계를 자동으로 이어가려면 `max_restarts`를 2로 설정합니다. 기본값은 0이며 재개해도 이미 쓴 횟수는 복원되지 않습니다.

함께 검증할 수 있는 작은 변경은 한 단계로 묶으세요. 새 세션을 여는 비용이 더 클 수 있고 제공자 캐시가 초기화된다는 보장도 없습니다. status의 `reported_usage.input`은 캐시 입력을 포함합니다. `cached`를 다시 더하지 마세요. 중단된 호출이나 호스트가 수치를 제공하지 않은 호출은 집계가 불완전할 수 있습니다.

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

## 설치와 제한

소스에서 `python3 tools/package.py /absolute/new-market`을 실행하면 로컬 마켓플레이스가 생성됩니다. [호스트별 설치 명령](README.md)을 참고하세요. 기존 v3와 다른 프로필을 쓰는 것을 권합니다. 실행기만 사용하는 경우 설치할 필요가 없습니다.

Claude는 내장 도구를 끄고 실행 전 훅을 적용합니다. Codex 자식은 사용자 플러그인을 끄고 읽기 전용 모드와 도구 제한을 사용합니다. Clawket은 매 도구 호출마다 실행권과 입력 버전, 작업 범위를 확인합니다. 호스트 종료 후 검증한 변경만 실행기가 반영합니다. 기존 대화나 다른 세션을 통제하지 않습니다.

최대 128개 UTF-8 일반 파일, 파일당 256 KiB, 총 1 MiB까지 지원합니다. 삭제, 숨김 경로, 링크, 제어 파일, 디렉터리 생성은 지원하지 않습니다. 승인 범위를 벗어난 제안은 전체를 거절합니다. 파일 교체는 개별 파일 단위로 원자적이므로 여러 파일을 쓰다 중단되면 실제 변경을 확인하세요. 같은 데이터 디렉터리를 사용하고 외부 편집기가 동시에 변경하지 않는 작업 공간에서 실행하세요.
