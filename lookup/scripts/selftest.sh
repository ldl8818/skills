#!/usr/bin/env bash
# lookup 通道自检：验证本地依赖、OpenCLI 桥接与注册表合约。
#
# 默认模式不查登录态，也不发平台搜索/正文请求。--auth 才使用有界
# quickCheck；--live 包含 --auth，并额外发一条最小真实查询。
# --search 独立执行 Exa 免 Key 真实搜索验收，不检查浏览器、不调用豆包搜索。
#
# 用法：
#   bash scripts/selftest.sh
#   bash scripts/selftest.sh --auth
#   bash scripts/selftest.sh --live
#   bash scripts/selftest.sh --search
#
# --live 会发真实查询，按授权运行；收尾警告须单独核对，不重派已完成动作。

set -uo pipefail

if [[ "$#" -gt 1 ]]; then
  printf '用法：bash scripts/selftest.sh [--auth|--live|--search]\n'
  exit 2
fi
AUTH=0
LIVE=0
case "${1:-}" in
  "") ;;
  --auth) AUTH=1 ;;
  --live) AUTH=1; LIVE=1 ;;
  --search)
    exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/search-check.py"
    ;;
  *)
    printf '用法：bash scripts/selftest.sh [--auth|--live|--search]\n'
    exit 2
    ;;
esac

PASS=0
FAIL=0
SKIP=0

ok() { printf '  \033[32m✓\033[0m %s\n' "$1"; PASS=$((PASS + 1)); }
bad() { printf '  \033[31m✗\033[0m %s\n' "$1"; FAIL=$((FAIL + 1)); }
skip() { printf '  \033[33m–\033[0m %s\n' "$1"; SKIP=$((SKIP + 1)); }
head_() { printf '\n\033[1m%s\033[0m\n' "$1"; }

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SELF_DIR/.." && pwd)"
PROVIDERS_JSON="$SKILL_DIR/references/providers.json"
# Bash 3.2 在 set -u 下展开真正的空数组会报 unbound variable；保留空哨兵。
TEMP_FILES=("")
TEMP_ROOT="${HOME:-}/tmp/lookup-runtime"
SELFTEST_LOCK_FILE="$TEMP_ROOT/lookup-selftest.v2.flock"
SELFTEST_LOCK_OWNED=0
SELFTEST_LOCK_HOLDER="$SELF_DIR/flock-holder.py"
SELFTEST_LOCK_HOLDER_PID=""
SELFTEST_LOCK_STATUS_FILE=""

prepare_runtime_dir() {
  [[ -n "${HOME:-}" ]] && [[ "$HOME" == /* ]] || return 1
  [[ ! -L "$HOME/tmp" ]] || return 1
  mkdir -p "$HOME/tmp" 2>/dev/null || return 1
  [[ -d "$HOME/tmp" ]] && [[ -O "$HOME/tmp" ]] || return 1
  [[ ! -L "$TEMP_ROOT" ]] || return 1
  mkdir -p "$TEMP_ROOT" 2>/dev/null || return 1
  chmod 700 "$TEMP_ROOT" 2>/dev/null || return 1
  [[ -d "$TEMP_ROOT" ]] && [[ -O "$TEMP_ROOT" ]] && [[ -w "$TEMP_ROOT" ]]
}

if ! prepare_runtime_dir; then
  printf '临时目录不可用：%s\n' "$TEMP_ROOT"
  exit 78
fi

acquire_selftest_lock() {
  local lock_status
  local attempt
  command -v python3 >/dev/null 2>&1 || return 78
  [[ -r "$SELFTEST_LOCK_HOLDER" ]] || return 78
  SELFTEST_LOCK_STATUS_FILE=$(mktemp "$TEMP_ROOT/lookup-selftest-lock.XXXXXX") || return 78
  TEMP_FILES+=("$SELFTEST_LOCK_STATUS_FILE")
  python3 "$SELFTEST_LOCK_HOLDER" "$SELFTEST_LOCK_FILE" "$SELFTEST_LOCK_STATUS_FILE" 0 "$$" &
  SELFTEST_LOCK_HOLDER_PID=$!
  for attempt in $(seq 1 100); do
    [[ -s "$SELFTEST_LOCK_STATUS_FILE" ]] && break
    kill -0 "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || break
    sleep 0.01
  done
  if [[ -s "$SELFTEST_LOCK_STATUS_FILE" ]]; then
    lock_status=$(<"$SELFTEST_LOCK_STATUS_FILE")
  else
    lock_status=78
  fi
  if [[ "$lock_status" -eq 75 ]]; then
    kill -TERM "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || true
    wait "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || true
    SELFTEST_LOCK_HOLDER_PID=""
    printf '已有 selftest 在跑。等它结束再试。\n'
    return 2
  fi
  if [[ "$lock_status" -ne 0 ]] || ! kill -0 "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null; then
    kill -TERM "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || true
    wait "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || true
    SELFTEST_LOCK_HOLDER_PID=""
    return 78
  fi
  SELFTEST_LOCK_OWNED=1
  return 0
}

cleanup_temp_files() {
  local temp_file
  for temp_file in "${TEMP_FILES[@]}"; do
    [[ -n "$temp_file" ]] || continue
    case "$temp_file" in
      "$TEMP_ROOT"/lookup-selftest-*)
        [[ ! -e "$temp_file" ]] || rm -f -- "$temp_file"
        ;;
    esac
  done
  if [[ "$SELFTEST_LOCK_HOLDER_PID" =~ ^[0-9]+$ ]]; then
    kill -TERM "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || true
    wait "$SELFTEST_LOCK_HOLDER_PID" 2>/dev/null || true
  fi
  SELFTEST_LOCK_HOLDER_PID=""
  SELFTEST_LOCK_OWNED=0
}
trap cleanup_temp_files EXIT

acquire_selftest_lock
lock_status=$?
[[ "$lock_status" -eq 0 ]] || exit "$lock_status"

# ---------- 1. 本地依赖 ----------
head_ "命令可用性"
for cmd in curl jq python3 node; do
  if command -v "$cmd" >/dev/null 2>&1; then
    ok "${cmd}（selftest 依赖）"
  else
    bad "$cmd 不在 PATH —— selftest 无法完成"
  fi
done

PROVIDERS_OK=0
if command -v jq >/dev/null 2>&1 && jq -e '
  (.version == 5)
  and ((.actions | type) == "object" and (.actions | length) > 0)
  and all(.actions[]; ((.providers | type) == "array" and (.providers | length) > 0))
  and all(.actions[]; (([.providers[].id] | length) == ([.providers[].id] | unique | length)))
  and all(.actions[].providers[];
    ((.id | type) == "string" and (.id | length) > 0)
    and (.type == "opencli" or .type == "cli" or .type == "http" or .type == "mcp-cli" or .type == "manual")
    and (.status == "active" or .status == "conditional" or .status == "broken")
  )
  and all(.actions[].providers[] | select(.type == "opencli" and (.status == "active" or .status == "conditional"));
    ((.command | type) == "string" and (.command | test("^[^/]+/[^/]+$")))
    and (.required_access == "read")
    and (.auth == "browser-session" or .auth == "none")
    and ((.required_args | type) == "array" and (.required_args | length) > 0)
    and ((.required_columns | type) == "array")
    and (((.policy_args // []) | type) == "array")
    and (((.local_effect // "none") == "none") or (.local_effect == "write" and .status == "conditional"))
    and all((.policy_args // [])[];
      ((.name | type) == "string" and (.name | length) > 0)
      and ((.value | type) == "string" and (.value | length) > 0)
    )
  )
  and (([.actions[].providers[] | select(.type == "opencli" and (.status == "active" or .status == "conditional")) | .command] | length) == ([.actions[].providers[] | select(.type == "opencli" and (.status == "active" or .status == "conditional")) | .command] | unique | length))
' "$PROVIDERS_JSON" >/dev/null 2>&1; then
  ok "providers.json v5 schema 与 OpenCLI 合约字段完整"
  PROVIDERS_OK=1
else
  bad "providers.json 不可解析、schema 错误或 OpenCLI 合约字段不完整"
fi

FETCH_SH="$SELF_DIR/fetch.sh"
if [[ -f "$FETCH_SH" && -f "$SELF_DIR/fetch_local.py" ]] && bash -n "$FETCH_SH"; then
  ok "lookup 本地提取脚本存在，Shell 语法通过"
else
  bad "fetch.sh 不在 $FETCH_SH —— 静态抓取通道失效"
fi

for script in find-url.mjs match-site.mjs ego-spaces.mjs opencli-profile.mjs opencli-run.mjs; do
  if [[ -f "$SELF_DIR/$script" ]] && node --check "$SELF_DIR/$script" 2>/dev/null; then
    ok "scripts/$script 可解析"
  else
    bad "scripts/$script 缺失或有语法错误"
  fi
done

extra_mjs_bad=0
extra_mjs_count=0
for mjs_path in "$SELF_DIR"/*.mjs; do
  [[ -f "$mjs_path" ]] || continue
  mjs_name="$(basename "$mjs_path")"
  case "$mjs_name" in
    find-url.mjs|match-site.mjs|ego-spaces.mjs|opencli-profile.mjs|opencli-run.mjs) continue ;;
  esac
  extra_mjs_count=$((extra_mjs_count + 1))
  if ! node --check "$mjs_path" 2>/dev/null; then
    bad "scripts/$mjs_name 存在语法错误"
    extra_mjs_bad=$((extra_mjs_bad + 1))
  fi
done
if [[ "$extra_mjs_count" -gt 0 && "$extra_mjs_bad" -eq 0 ]]; then
  ok "其余 ${extra_mjs_count} 个 .mjs 脚本语法通过"
fi

py_bad=0
py_count=0
for py_path in "$SELF_DIR"/*.py; do
  [[ -f "$py_path" ]] || continue
  py_name="$(basename "$py_path")"
  py_count=$((py_count + 1))
  if ! python3 -B -c 'import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], "exec")' "$py_path" 2>/dev/null; then
    bad "scripts/$py_name 存在语法错误"
    py_bad=$((py_bad + 1))
  fi
done
if [[ "$py_count" -gt 0 && "$py_bad" -eq 0 ]]; then
  ok "全部 ${py_count} 个 Python 脚本语法通过"
fi

# 搜索路由单源（search_routes.py）与 MCP、文档、架构图源的契约，纯离线。
# 未随包提供契约测试或路由模块（精简安装、测试夹具）时跳过，不判失败。
if [[ ! -f "$SKILL_DIR/tests/test_search_routes_contract.py" || ! -f "$SELF_DIR/search_routes.py" ]]; then
  skip "未随包提供搜索路由契约测试，跳过路由一致性检查"
elif route_out=$(cd "$SKILL_DIR" && python3 -B -m unittest tests.test_search_routes_contract 2>&1); then
  ok "搜索路由契约一致（代码、MCP、文档与架构图源）"
else
  bad "搜索路由契约漂移：$(printf '%s' "$route_out" | grep -m1 -E 'drifted|missing|not a prefix|unrecognised|must not' | cut -c1-200)"
fi

# 架构图与当前版本、图源是否一致，纯离线。
if [[ ! -f "$SKILL_DIR/tests/test_diagrams.py" || ! -d "$SKILL_DIR/assets/src" ]]; then
  skip "未随包提供架构图源，跳过架构图检查"
elif (cd "$SKILL_DIR" && python3 -B -m unittest tests.test_diagrams >/dev/null 2>&1); then
  ok "架构图与当前版本、图源一致"
else
  bad "架构图已过期：先核对图中内容，再运行 node assets/src/render.mjs"
fi

# 平台能力表（platform_routes.py）与 MCP、Skill 台账的契约，纯离线。
if [[ ! -f "$SKILL_DIR/tests/test_platform_routes_contract.py" || ! -f "$SELF_DIR/platform_routes.py" ]]; then
  skip "未随包提供平台能力契约测试，跳过 MCP 能力一致性检查"
elif platform_out=$(cd "$SKILL_DIR" && python3 -B -m unittest tests.test_platform_routes_contract 2>&1); then
  ok "平台能力契约一致（MCP 与 Skill 台账）"
else
  bad "平台能力契约漂移：$(printf '%s' "$platform_out" | grep -m1 -E 'AssertionError|Error' | cut -c1-200)"
fi

RUNNER_OK=0
runner_stderr=$(mktemp "$TEMP_ROOT/lookup-selftest-version.XXXXXX")
TEMP_FILES+=("$runner_stderr")
runner_version=$(node "$SELF_DIR/opencli-run.mjs" --version 2>"$runner_stderr")
runner_status=$?
if [[ "$runner_status" -eq 0 ]] && [[ "$runner_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  ok "OpenCLI 策略入口可执行（${runner_version}）"
  RUNNER_OK=1
else
  runner_error=$(<"$runner_stderr")
  bad "OpenCLI 策略入口运行失败：${runner_version:0:100} ${runner_error:0:180}"
fi

if [[ "$PROVIDERS_OK" -eq 1 ]]; then
  while IFS=$'	' read -r cmd required; do
    if [[ "$cmd" == "opencli" && "$RUNNER_OK" -eq 1 ]]; then
      ok "opencli（已通过托管入口就绪）"
    elif command -v "$cmd" >/dev/null 2>&1; then
      ok "${cmd}（provider 依赖）"
    elif [[ "$required" == true ]]; then
      bad "$cmd 不在 PATH —— active provider 不可用"
    else
      skip "$cmd 未安装，仅影响 conditional 候选；按任务需要启用"
    fi
  done < <(jq -r '[.actions[].providers[] | select(.status == "active" or .status == "conditional")
    | {bin: (if .type == "opencli" then "opencli" else .bin end), required: (.status == "active")}
    | select(.bin != null)] | group_by(.bin)[] | [.[0].bin, (any(.[]; .required) | tostring)] | @tsv' "$PROVIDERS_JSON")
else
  skip "策略台账无效，无法派生 provider 依赖"
fi

# ---------- 2. OpenCLI L3 健康门禁 ----------
head_ "OpenCLI 原生 doctor（无平台业务查询）"
L3_OK=0
if [[ -x "$SELF_DIR/opencli-health.sh" ]] && command -v jq >/dev/null 2>&1; then
  health_output=$(bash "$SELF_DIR/opencli-health.sh")
  health_status=$?
  if [[ "$health_status" -eq 0 ]] && jq -e '.ok == true and .state == "ready"' >/dev/null 2>&1 <<<"$health_output"; then
    selected_profile=$(jq -r '.profile' <<<"$health_output")
    ok "daemon + Profile ${selected_profile} 扩展状态就绪（尚未验证平台业务）"
    L3_OK=1
  else
    state=$(jq -r '.state // "invalid_health_output"' <<<"$health_output" 2>/dev/null || printf 'invalid_health_output')
    next=$(jq -r '.next_step // "inspect_native_doctor_report"' <<<"$health_output" 2>/dev/null || printf 'check_opencli_health')
    bad "OpenCLI 连接诊断：${state}；下一步：${next}；未测试平台动作"
  fi
else
  bad "scripts/opencli-health.sh 缺失、不可执行或 jq 不可用"
fi

# ---------- 3. OpenCLI 公开帮助与策略合约 ----------
head_ "OpenCLI 命令合约（按动作读取公开帮助）"
if [[ "$RUNNER_OK" -eq 1 && "$PROVIDERS_OK" -eq 1 ]]; then
  while IFS= read -r spec; do
    command_id=$(jq -r '.command' <<<"$spec")
    provider_status=$(jq -r '.status' <<<"$spec")
    site=${command_id%%/*}
    name=${command_id#*/}
    help_output=$(node "$SELF_DIR/opencli-run.mjs" "$site" "$name" --help -f json)
    help_status=$?
    if [[ "$help_status" -ne 0 ]]; then
      bad "$command_id 帮助不可读；未完成合约检查"
      continue
    fi
    if [[ "$provider_status" == conditional ]] && jq -e --arg site "$site" --arg name "$name" '
      (.site == $site and (.commands | type == "array") and all(.commands[]; .name != $name))
      or (.name == "opencli" and (.site_adapters.sites | type == "array")
          and .site_adapters.count == (.site_adapters.sites | length)
          and (.site_adapters.sites | index($site)) == null)
    ' >/dev/null 2>&1 <<<"$help_output"; then
      skip "$command_id conditional 候选未注册；当前任务不得调用"
      continue
    fi
    if jq -e --argjson spec "$spec" --arg site "$site" --arg name "$name" '
      ([.positionals[], .command_options[], .browser_common_options[]?]) as $args
      | .site == $site and .name == $name and .access == $spec.required_access
      and ((($spec.required_args // []) - ($args | map(.name))) | length == 0)
      and ((($spec.required_columns // []) - (.columns // [])) | length == 0)
      and all(($spec.policy_args // [])[];
        . as $policy | any($args[];
          .name == $policy.name and (.positional != true)
          and (((.choices // []) | index($policy.value)) != null)))
    ' >/dev/null 2>&1 <<<"$help_output"; then
      ok "$command_id 只读参数、策略取值与字段合约通过"
    else
      bad "$command_id 缺失、变为写操作或参数／策略／字段合约漂移"
    fi
  done < <(jq -c '.actions[].providers[] | select(.type == "opencli" and (.status == "active" or .status == "conditional"))' "$PROVIDERS_JSON")
else
  skip "OpenCLI 或策略台账不可用，跳过合约验证"
fi

if [[ "$RUNNER_OK" -eq 1 && -f "$SELF_DIR/platform_routes.py" ]]; then
  if platform_drift=$(python3 -B "$SELF_DIR/platform_routes.py" --check 2>&1); then
    ok "MCP 平台能力表所用动作、参数和取值在已安装 OpenCLI 中均可用"
    platform_new=$(grep -c '^not exposed: ' <<<"$platform_drift")
    if [[ "$platform_new" -gt 0 ]]; then
      skip "上游新增 ${platform_new} 项，MCP 默认不开放；清单见 platform_routes.py --check"
    fi
  else
    bad "MCP 平台能力表与已安装 OpenCLI 不一致：$(printf '%s' "$platform_drift" | head -3 | tr '\n' ';' | cut -c1-300)"
  fi
fi

# ---------- 4. --auth 有界登录态检查 ----------
head_ "平台登录态（有界 quickCheck）"
if [[ "$AUTH" -ne 1 ]]; then
  skip "未加 --auth，跳过登录态检查"
elif [[ "$L3_OK" -eq 1 ]] && [[ "$PROVIDERS_OK" -eq 1 ]] && command -v jq >/dev/null 2>&1; then
  expected_auth_set=$(jq -c '[.actions[] | .providers[] | select(.type == "opencli" and .status == "active" and .auth == "browser-session") | .command | split("/")[0]] | unique | sort' "$PROVIDERS_JSON")
  auth_sites=$(jq -r 'join(",")' <<<"$expected_auth_set")
  expected_auth=$(jq 'length' <<<"$expected_auth_set")
  if [[ "$expected_auth" -eq 0 ]]; then
    skip "策略台账没有需要浏览器登录态的 OpenCLI 站点"
  else
    auth_stderr=$(mktemp "$TEMP_ROOT/lookup-selftest-auth.XXXXXX")
    TEMP_FILES+=("$auth_stderr")
    auth_output=$(node "$SELF_DIR/opencli-run.mjs" auth status --site "$auth_sites" --timeout 8 --concurrency 1 -f json 2>"$auth_stderr")
    auth_status=$?
    if [[ "$auth_status" -eq 0 ]] && jq -e '.ok == true and (.data | type == "array")' >/dev/null 2>&1 <<<"$auth_output"; then
      auth_output=$(jq -c '.data' <<<"$auth_output")
      actual_auth=$(jq 'length' <<<"$auth_output")
      actual_auth_set=$(jq -c '[.[].site] | unique | sort' <<<"$auth_output")
      if [[ "$actual_auth" -eq "$expected_auth" ]] && [[ "$actual_auth_set" == "$expected_auth_set" ]]; then
        ok "auth status 完整覆盖 $actual_auth 个目标站点"
      else
        bad "auth status 站点集合不符：期望 ${expected_auth_set}，实际 ${actual_auth_set}"
      fi

      while IFS= read -r row; do
        site=$(jq -r '.site' <<<"$row")
        status=$(jq -r '.status' <<<"$row")
        case "$status" in
          logged_in) ok "$site 登录态在" ;;
          not_logged_in) bad "$site 未登录 —— L2 问题，不换同登录态浏览器" ;;
          unknown) bad "$site quickCheck 不支持或无法判断 —— 登录态未验证，不自动升级为 full 检查" ;;
          error) bad "$site 登录态检查失败：$(jq -r '.error // "unknown"' <<<"$row" | cut -c1-120)" ;;
          *) bad "$site 返回未知状态：$status" ;;
        esac
      done < <(jq -c '.[]' <<<"$auth_output")
    else
      bad "opencli auth status 未返回成功 JSON 信封与数组"
      printf '      返回：%s\n' "${auth_output:0:160}"
    fi
    cat "$auth_stderr" >&2
    unlink "$auth_stderr"
  fi
else
  skip "L3 不通、策略台账无效或 jq 缺失，跳过登录态检查"
fi

# ---------- 5. --live 真实最小查询 ----------
if [[ "$LIVE" -eq 1 && "$L3_OK" -eq 1 ]]; then
  head_ "真实查询（使用原生 owned tab 收尾）"
  probe_word="ai"
  export OPENCLI_BROWSER_COMMAND_TIMEOUT=15

  valid_live_output() {
    local validator="$1"
    local out="$2"
    case "$validator" in
      json-list) jq -e '.ok == true and (.data | type == "array" and length > 0)' >/dev/null 2>&1 <<<"$out" ;;
      text) [[ -n "${out//[[:space:]]/}" ]] ;;
      *) return 2 ;;
    esac
  }

  run_live() {
    local label="$1"
    local validator="$2"
    local out
    local stderr_file
    local stderr
    shift 2

    stderr_file=$(mktemp "$TEMP_ROOT/lookup-selftest-live.XXXXXX") || {
      bad "$label 无法创建 stderr 临时文件"
      return
    }
    TEMP_FILES+=("$stderr_file")

    if out=$("$@" 2>"$stderr_file"); then
      if valid_live_output "$validator" "$out"; then
        ok "$label 返回有效内容"
      else
        bad "$label 退出 0，但内容无效：${out:0:120}"
      fi
    else
      stderr=$(<"$stderr_file")
      bad "$label 查询失败：${stderr:0:120}"
    fi
    cat "$stderr_file" >&2
    rm -f -- "$stderr_file"
  }

  run_live "OpenCLI B站 search" json-list node "$SELF_DIR/opencli-run.mjs" bilibili search "$probe_word" --type video -f json --limit 1 --window background --site-session ephemeral --keep-tab false
else
  head_ "真实查询"
  skip "未加 --live 或桥接门禁未就绪，跳过平台业务请求"
fi

# ---------- 汇总 ----------
GUARD_STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/lookup"
GUARD_LOG="$GUARD_STATE_DIR/entry-guard.log"
GUARD_ERR_LOG="$GUARD_STATE_DIR/entry-guard.err.log"
if [[ -f "$GUARD_LOG" || -f "$GUARD_ERR_LOG" ]]; then
  guard_ok=1
  if [[ -f "$GUARD_LOG" ]]; then
    last_guard_line=$(tail -n 1 "$GUARD_LOG" 2>/dev/null || true)
    if [[ "$last_guard_line" == *"ERROR"* ]]; then
      bad "入口守卫最近一次记录含 ERROR：${last_guard_line:0:140}"
      guard_ok=0
    fi
  fi
  if [[ -s "$GUARD_ERR_LOG" ]]; then
    last_err_line=$(tail -n 1 "$GUARD_ERR_LOG" 2>/dev/null || true)
    bad "入口守卫 stderr 日志非空：${last_err_line:0:140}"
    guard_ok=0
  fi
  if [[ "$guard_ok" -eq 1 ]]; then
    ok "入口守卫日志无最新报错"
  fi
else
  skip "未发现入口守卫日志（如未安装 macOS LaunchAgent 守卫属正常）"
fi
skip "Exa／豆包搜索未在本模式验证；--search 单独验证 Exa 免 Key 搜索"
printf '\n\033[1m结果\033[0m  通过 %d  失败 %d  跳过 %d\n' "$PASS" "$FAIL" "$SKIP"
if [[ "$FAIL" -gt 0 ]]; then
  printf '失败项按 references/failure-domains.md 定位到 provider/site/action 或 bridge/profile；结果未知时先观察原任务，再决定下一步。\n'
  exit 1
fi
exit 0
