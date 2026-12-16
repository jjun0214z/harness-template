#!/usr/bin/env bash
# Orca 작업자 세션을 띄워 과제를 맡긴다. 저장소에 새 워크트리 + 고른 에이전트 세션 하나를 만든다.
# - 워크트리 자리는 harness.json layout 을 따른다.
#   안쪽 배치(works_dir 가 하네스 안): 하네스(work.py worktree)가 <하네스>/.works/<작업이름>/<저장소 폴더> 에 git worktree 를 만들고(이미 있으면 그대로 쓴다.
#   work.py new 로 연 작업이면 작업이름에 번호 T-0001 또는 폴더 이름 T-0001-<제목> 을 준다. 브랜치도 그 작업의 것을 쓴다) Orca 는 그 경로에 작업자만 띄운다.
#   옛 옆 배치: 전처럼 Orca 가 자기 작업 폴더(~/orca/workspaces)에 워크트리를 만든다. ORCA_WORKTREE_MODE=orca|harness 로 바꿀 수 있다.
# - Orca 저장소는 이름이 아니라 경로로 고른다(다른 프로젝트에 같은 이름의 저장소가 등록돼 있어도 섞이지 않는다).
# - 기준 브랜치는 harness.json 저장소 목록을 따른다. 하네스 자체 작업은 'harness' 또는 하네스 폴더 이름.
#   origin/<기준> 이 있으면 그것, 없으면(원격이 없는 저장소) 로컬 <기준>. 둘 다 없으면 멈춘다.
# - worker-start 결과가 불명확해도 자동 재실행하지 않는다. 기존 Dispatch 권한을 회수하면 일하는 작업자가 보고할 수 없다.
# - 모델은 고정하지 않는다. 필요할 때만 ORCA_CLAUDE_MODEL · ORCA_MODEL 로 Claude 에, ORCA_CODEX_MODEL(· ORCA_CODEX_EFFORT) 로 Codex 에 override 한다.
#
# 사용: bash scripts/orca-worker.sh [--agent claude|codex] [--base <ref>] <저장소 키|폴더> <작업이름> <과제 글 | @파일>
#       ORCA_RUN=<run_id> 를 주면 그 실행(run)에 과제를 붙인다. 없으면 새로 만든다.
set -uo pipefail
. "$(dirname "$0")/orca-common.sh"

agent="${ORCA_AGENT:-}"; base_ref="${ORCA_BASE:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --agent) [ $# -ge 2 ] || { echo "--agent 뒤에 claude 또는 codex 가 필요하다"; exit 2; }; agent="$2"; shift 2 ;;
    --base) { [ $# -ge 2 ] && [ -n "$2" ]; } || { echo "--base 뒤에 기준 ref 가 필요하다"; exit 2; }; base_ref="$2"; shift 2 ;;
    *) break ;;
  esac
done
engines="$(cfg "' '.join(c['engines'])")"
[ -n "$agent" ] || { [ -n "${CODEX_SESSION_ID:-${CODEX_THREAD_ID:-}}" ] && agent=codex || agent="${engines%% *}"; }
case " $engines " in *" $agent "*) ;; *) echo "이 하네스가 쓰지 않는 에이전트: $agent (harness.json engines: $engines)"; exit 2 ;; esac
[ $# -eq 3 ] || { sed -n 8,9p "$0"; exit 2; }   # 위 「사용:」 두 줄
repo="$1"; name="$2"; spec="$3"
[ "${spec:0:1}" = "@" ] && spec="$(cat "${spec:1}")"
info="$(repo_info "$repo")" || { echo "모르는 저장소: $repo (harness.json 에 없다)"; exit 2; }
read -r dir base_name local_path <<< "$info"
spec="$spec

---
[작업자 공통] 배정된 $dir 저장소의 이 워크트리에서만 일한다. 고쳤으면 커밋까지 하고 push 하지 않는다(오케스트레이터가 검토 뒤 올린다).
이 세션은 이 과제 하나만 한다. 끝내면 다음 일을 이어받지 않는다(새 일은 새 세션이 한다). 다음 사람이 이 대화 없이 이어받도록 결과 · 파일 자리 · 남은 일을 인계 한 장(3KB 안)에 적고 보고 본문에 그 경로를 넣는다. 인계는 커밋하거나 워크트리 밖에 둔다(커밋 안 된 파일이 남으면 정리가 멈춘다).
기다리려고 차례를 붙들지 않는다(sleep · 파일 기다리기 반복 금지). 명령은 묶어서 적게 부른다.
끝나면 $ORCA orchestration send --type worker_done --outcome succeeded --subject \"<한 줄 요약>\" --body \"<바꾼 파일 · 검증 명령과 결과 · 커밋 SHA>\" --task-id <task_id> --dispatch-id <dispatch_id> --from <handle> 로 보고한다(실패면 --outcome failed).
중간 지시 확인: 커밋마다, 테스트를 돌린 뒤, worker_done 직전에 $ORCA orchestration check --terminal <handle> --json 으로 새 지시를 읽고 따른다. consumer_fenced 가 나오면 멈춘다.
끝내기 전: 자기가 띄운 개발 서버 · 검수용 크롬 · adb 서버를 끄고, 다시 만들 수 있는 찌꺼기는 정확한 경로를 rm -rf 로 바로 지운다. trash · Finder 휴지통으로 보내지 않는다(용량이 그대로 남는다). ~/Documents 와 사용자 파일은 지우지 않는다.
막히면 $ORCA orchestration send --type escalation --subject \"<무엇이 막혔나>\" --body \"<선택지>\" 로 묻는다."
# 기준 ref 는 그 저장소에 실제로 있는 것만 쓴다. 원격이 없는 저장소에는 origin/<기준> 이 없다(로컬 기준 브랜치로 떨어진다).
{ read -r repos_root; read -r works_root; read -r works_mode; read -r harness_main; } <<< "$(place_info)"
[ -n "${repos_root:-}" ] && [ -n "${works_root:-}" ] && [ -n "${harness_main:-}" ] || { echo "배치를 읽지 못했다($HARNESS_ROOT/harness.json layout). 멈춘다."; exit 2; }
projects="${ORCA_PROJECTS_DIR:-$repos_root}"
# 하네스 자신(키 harness)은 배치와 무관하게 하네스 본 체크아웃이다(.repos 아래에서 찾지 않는다)
[ "${local_path:-}" = "@harness" ] && local_path="$harness_main"
repo_dir="${local_path:-$projects/$dir}"   # 연결한 저장소는 그 경로 그대로
has_ref() { git -C "$repo_dir" rev-parse --verify --quiet "$1^{commit}" >/dev/null 2>&1; }
if [ -n "$base_ref" ]; then
  has_ref "$base_ref" || { echo "기준 ref 없음: $repo_dir 에 '$base_ref' 가 없다. 멈춘다."; exit 2; }
  base="$base_ref"
elif has_ref "origin/$base_name"; then
  base="origin/$base_name"
elif has_ref "$base_name"; then
  base="$base_name"
else
  echo "기준 브랜치 없음: $repo_dir 에 'origin/$base_name' 도 '$base_name' 도 없다. 멈춘다."; exit 2
fi

coord="${ORCA_TERMINAL_HANDLE:-}"
[ -n "$coord" ] || coord="$("$ORCA" terminal list --json | j "next((t['handle'] for t in (r.get('terminals') or []) if t.get('title')=='coordinator' and t.get('worktreePath')=='$HARNESS_ROOT'), '')")"
[ -n "$coord" ] || coord="$("$ORCA" terminal create --worktree "path:$HARNESS_ROOT" --title coordinator --json | j "r['terminal']['handle']")"

run="${ORCA_RUN:-}"
if [ -z "$run" ]; then
  out="$("$ORCA" orchestration run-create --objective "$dir: $name" --from "$coord" --json 2>&1)"
  run="$(echo "$out" | j "r.get('runId') or (r.get('run') or {}).get('id') or ''")"
  [ -n "$run" ] || { echo "run 생성 실패: $out" | head -c 1500; exit 1; }
fi
model_args=()
claude_model="${ORCA_CLAUDE_MODEL:-${ORCA_MODEL:-}}"
[ -n "$claude_model" ] && [ "$agent" = claude ] && model_args=(--model "$claude_model")
[ -n "${ORCA_CODEX_MODEL:-}" ] && [ "$agent" = codex ] && model_args=(--model "$ORCA_CODEX_MODEL" --effort "${ORCA_CODEX_EFFORT:-medium}")
mode="${ORCA_WORKTREE_MODE:-}"
[ -n "$mode" ] || { [ "$works_mode" = inside ] && mode=harness || mode=orca; }
made_wt=""
if [ "$mode" = harness ]; then
  # 워크트리는 하네스가 만든다. 자리 · 브랜치 이름은 work.py 한 곳이 정한다(work.py new 로 연 작업과 같은 길):
  # 열린 작업(번호 T-0001 · 폴더 이름)이면 그 작업 폴더와 그 작업의 브랜치, 아니면 <워크트리 폴더>/<작업이름>/<저장소 폴더> 에 브랜치 <작업이름>.
  # 실패 이유(git 이 말한 것 · 맞는 작업 폴더가 여러 개 등)는 work.py 가 그대로 보여 주고, 빈 작업 폴더를 남기지 않는다.
  base_args=()
  [ -n "$base_ref" ] && base_args=(--base "$base_ref")
  made_wt="$("$PY" "$HARNESS_ROOT/harness/scripts/work.py" --root "$HARNESS_ROOT" worktree "$repo" "$name" ${base_args[@]+"${base_args[@]}"})" \
    || { echo "워크트리를 준비하지 못했다(위 이유). 작업자를 띄우지 않는다."; exit 1; }
  [ -d "$made_wt" ] || { echo "워크트리 경로를 받지 못했다: '$made_wt'. 멈춘다."; exit 1; }
  made_wt="$(cd "$made_wt" && pwd -P)"   # 작업 폴더가 링크(외장 디스크)면 Orca 는 실제 경로로만 알아본다
  # 있는 워크트리에는 만들 때 쓰는 옵션(--repo · --base-branch · --name · --display-name)을 주지 않는다(Orca 가 거절한다)
  place_args=(--worktree "path:$made_wt")
else
  place_args=(--worktree new-top-level --repo "path:$repo_dir" --base-branch "$base" --name "$name" --display-name "$dir: $name")
fi
out="$("$ORCA" orchestration worker-start --spec "$spec" --task-title "$dir: $name" "${place_args[@]}" --agent "$agent" \
  ${model_args[@]+"${model_args[@]}"} --run "$run" --from "$coord" --json 2>&1)"
start_status=$?
task="$(echo "$out" | j "r.get('taskId','')")"
dispatch="$(echo "$out" | j "r.get('dispatchId','')")"
left_note() {  # 작업자가 안 떴어도 하네스가 만든 워크트리 · 브랜치는 남는다
  [ -n "$made_wt" ] || return 0
  echo "워크트리는 남아 있다: $made_wt (브랜치 $(git -C "$made_wt" symbolic-ref --short HEAD 2>/dev/null || echo '?'))."
  echo "  같은 명령을 다시 돌리면 이 워크트리를 그대로 쓴다. 필요 없으면: git -C \"$repo_dir\" worktree remove \"$made_wt\""
}
[ -n "$task" ] || { echo "작업자 시작 실패: $out" | head -c 1500; echo; left_note; exit 1; }
term="$("$ORCA" orchestration dispatch-show --task "$task" --json | j "r['dispatch']['assignee_handle']")"
wt="$("$ORCA" terminal list --json | j "next((t['worktreePath'] for t in (r.get('terminals') or []) if t['handle']=='$term'), '')")"
[ -n "$wt" ] || wt="$made_wt"
cat <<OUT
작업자: $dir / $name · 에이전트 $agent · 기준 $base
  run $run · task $task · dispatch $dispatch · terminal $term
  워크트리 $wt
보고 기다리기:
  $ORCA orchestration check --wait --types worker_done,escalation,question --terminal $coord --timeout-ms 1800000 --json
중간 지시 보내기:
  bash $HARNESS_ROOT/scripts/orca-send-worker.sh $dispatch "<제목>" @본문파일
검토 · push 뒤 정리:
  bash $HARNESS_ROOT/scripts/orca-finish-worker.sh $dispatch "$wt"
OUT
if [ "$start_status" -ne 0 ]; then
  echo "worker-start 가 준비 완료를 증명하지 못했다. 자동 재실행하지 않는다. 확인:" >&2
  echo "  $ORCA orchestration worker-show --dispatch $dispatch --json" >&2
  left_note >&2
  exit "$start_status"
fi
