#!/usr/bin/env bash
# scripts/ship-mail.sh
# ship-mail — file-based mailbox bus between ship sessions (pilot).
# Spec: docs/specs/ship-mail-pilot.md
#
# Delivery = one atomic file write into the recipient's inbox directory.
# Zero model turns, zero daemons, zero journal: the files are the truth.
#
# Usage:
#   ship-mail.sh send --to <sid> --from <sid> [--title <t>] [--ref <r>] (--file <path> | --stdin | --text <msg>)
#   ship-mail.sh self-check             # transport guard: lint+mandate hook готовы
#   ship-mail.sh inbox <sid>                     # list unread (count + one line per letter)
#   ship-mail.sh show <sid> [<filename>]         # print letter(s); without name — all unread
#   ship-mail.sh ack <sid> <filename>|all        # move letter(s) to read/
#   ship-mail.sh status <sid>                    # unread/read counts
#
# Exit codes:
#   0 ok · 1 usage/sanity · 2 body or letter file missing · 3 duplicate (idempotency)
#   4 address not in peer-registry (INC-18: ids from chat are not canonical)
#   5 registry file missing/unreadable
#
# ВАЖНО (урок канала ЦСПиМ 2026-10-31): текст письма передавай через --file
# или --stdin.
#   --text принимает строку из shell: обратные кавычки, $( ), ${ }, ! и \ внутри неё
#   исполняются оболочкой и ВЫРЕЗАЮТ содержимое — письмо уходит тронутым.
#   Правило: тело письма с разметкой/переменными — только --file или --stdin.
#
# Env:
#   SHIP_MAIL_HOME     mailbox root (default ~/.local/share/ship-mail)
#   SHIP_MAIL_REGISTRY peer-registry path (default OpenCode-Vault peer-registry.md)

set -euo pipefail

MAIL_HOME="${SHIP_MAIL_HOME:-$HOME/.local/share/ship-mail}"
SENT_LOG="${SHIP_MAIL_SENT_LOG:-$MAIL_HOME/sent.jsonl}"
REGISTRY="${SHIP_MAIL_REGISTRY:-$HOME/Projects/OpenCode-Vault/04-Memory/peer-registry.md}"
# Канонический путь САМОГО скрипта: даже если запущены через симлинк,
# инструменты транспорта ищутся рядом каноном, а не рядом путём вызова.
SELF_PATH="$(readlink -f "${BASH_SOURCE[0]:-$0}")"
SELF_DIR="$(dirname "$SELF_PATH")"
# Снапшот реестра адресов: рабочее дерево волта живёт под чужими ветками, и сессия,
# ушедшая на ветку без 04-Memory/peer-registry.md, ломала отправку всем (INC: «registry
# not readable»). Реестр берём из git-объекта той ветки, где он зафиксирован.
REGISTRY_SNAPSHOT="${SHIP_MAIL_REGISTRY_SNAPSHOT:-$MAIL_HOME/peer-registry.snapshot.md}"
VAULT="${SHIP_MAIL_VAULT:-$HOME/Projects/OpenCode-Vault}"

refresh_registry_snapshot() {
  # КАНОН (мандат ЦУ 11.12): реестр читается из ОПУБЛИКОВАННОЙ базы, а выбор —
  # по времени коммита, трогавшего файл, а не по имени ветки. Локальная `main`
  # отставала на 28 коммитов, и почта читала устаревший реестр молча — отказ
  # выглядел как «адреса нет».
  local stamp="$MAIL_HOME/registry-fetch.stamp" offline=0 now
  local path="04-Memory/peer-registry.md"
  now="$(date +%s)"
  mkdir -p "$MAIL_HOME" 2>/dev/null || true   # нужен и для worktree-ветки

  if [[ -d "$VAULT/.git" ]]; then
    # fetch origin main: не дольше 3 с, кэш 60 с (не тормозим каждую отправку)
    local last=0
    [[ -r "$stamp" ]] && last="$(cat "$stamp" 2>/dev/null || echo 0)"
    if (( now - last >= 60 )); then
      if timeout 3 git -C "$VAULT" fetch --quiet origin main 2>/dev/null; then
        printf '%s\n' "$now" > "$stamp" 2>/dev/null || true
      else
        offline=1
        printf '%s\n' "$now" > "$stamp" 2>/dev/null || true
      fi
    fi

    # Кандидаты: для каждого ref — коммит, последним трогавший файл, и его время.
    local refs=(origin/main main HEAD) best_ref="" best_sha="" best_ts=0
    local ref sha ts
    for ref in "${refs[@]}"; do
      git -C "$VAULT" rev-parse --verify -q "$ref" >/dev/null 2>&1 || continue
      read -r sha ts < <(git -C "$VAULT" log -1 --format='%H %ct' "$ref" -- "$path" 2>/dev/null || true)
      [[ -n "${sha:-}" && -n "${ts:-}" ]] || continue
      if (( ts > best_ts )); then best_ts="$ts"; best_sha="$sha"; best_ref="$ref"; fi
    done
    # Последний коммит по всем ref (если файл жил только в task-ветке)
    if [[ -z "$best_sha" ]]; then
      read -r sha ts < <(git -C "$VAULT" log --all -1 --format='%H %ct' -- "$path" 2>/dev/null || true)
      [[ -n "${sha:-}" ]] && { best_sha="$sha"; best_ref="any-ref"; best_ts="${ts:-0}"; }
    fi

    if [[ -n "$best_sha" ]] && git -C "$VAULT" show "$best_sha:$path" > "$REGISTRY_SNAPSHOT".tmp 2>/dev/null; then
      # Паспорт: откуда взят реестр — видно всегда
      local taken; taken="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      { printf '<!-- registry: ref=%s commit=%s taken=%s offline=%s -->\n' \
          "$best_ref" "$best_sha" "$taken" "$offline"
        cat "$REGISTRY_SNAPSHOT".tmp; } > "$REGISTRY_SNAPSHOT".tmp2
      mv -f "$REGISTRY_SNAPSHOT".tmp2 "$REGISTRY_SNAPSHOT"
      rm -f "$REGISTRY_SNAPSHOT".tmp
      REGISTRY="$REGISTRY_SNAPSHOT"

      # Расхождение — предупреждение, не тишина
      if [[ "$best_ref" != "origin/main" ]] && git -C "$VAULT" rev-parse --verify -q origin/main >/dev/null 2>&1; then
        local newer; newer="$(git -C "$VAULT" rev-list --count "$best_sha..origin/main" -- "$path" 2>/dev/null || echo 0)"
        if [[ "${newer:-0}" != "0" ]]; then
          echo "ship-mail: реестр: fallback на $best_ref, origin/main свежее на $newer коммит(ов)" >&2
        fi
      fi
      # Незакоммиченная правка в дереве в снапшот не попадает — сказать об этом
      if ! git -C "$VAULT" diff --quiet -- "$path" 2>/dev/null \
         || ! git -C "$VAULT" diff --cached --quiet -- "$path" 2>/dev/null; then
        echo "ship-mail: реестр в дереве изменён (незакоммичен), в снапшот не попал; источник — $best_ref" >&2
      fi
      return 0
    fi
  fi

  # Последнее средство: живой файл рабочего дерева (без git-канона)
  if [[ -r "$REGISTRY" ]]; then
    { printf '<!-- registry: ref=worktree taken=%s offline=%s -->\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${offline:-1}"
      cat "$REGISTRY"; } > "$REGISTRY_SNAPSHOT".tmp 2>/dev/null || true
    if [[ -s "$REGISTRY_SNAPSHOT.tmp" ]]; then
      mv -f "$REGISTRY_SNAPSHOT".tmp "$REGISTRY_SNAPSHOT"
      REGISTRY="$REGISTRY_SNAPSHOT"
    fi
    return 0
  fi
  return 1
}


registry_show() {
  # Диагностика источника реестра: паспорт снапшота + путь. Только чтение.
  if ! refresh_registry_snapshot; then
    echo "registry: недоступен (нет git и нет файла: $REGISTRY)" >&2
    return 1
  fi
  head -1 "$REGISTRY"
  echo "path=$REGISTRY"
}

fail() {
  local code="${2:-1}"
  echo "ship-mail: $1" >&2
  exit "$code"
}

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
}

# Sanity: a session id is ses_<alnum>; anything else is not addressable here.
sid_sane() {
  case "$1" in
    ses_[A-Za-z0-9]*) return 0 ;;
    *) return 1 ;;
  esac
}

registry_check() {
  local sid="$1" role="$2"
  sid_sane "$sid" || fail "$role '$sid' is not a session id (ses_...)" 1
  if [[ ! -r "$REGISTRY" ]]; then
    refresh_registry_snapshot || fail "registry not readable: $REGISTRY (и git-снапшот недоступен)" 5
  fi
  # Двойной источник: рабочее дерево волта живёт под чужими ветками, и адрес может
  # отсутствовать в текущей, но быть в последней зафиксированной версии реестра.
  if ! grep -q "$sid" "$REGISTRY" 2>/dev/null; then
    refresh_registry_snapshot >/dev/null 2>&1 || true
    if [[ -r "$REGISTRY_SNAPSHOT" ]] && grep -q "$sid" "$REGISTRY_SNAPSHOT" 2>/dev/null; then
      REGISTRY="$REGISTRY_SNAPSHOT"
    else
      fail "$role '$sid' not in peer-registry — register the session first (INC-18)" 4
    fi
  fi
}

# Quote a string as a YAML double-quoted scalar.
yaml_str() {
  local s="$1"
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  printf '"%s"' "$s"
}

inbox_dir() {
  printf '%s/inbox/%s' "$MAIL_HOME" "$1"
}

# transport guard: линт и журнал номеров обязательны. Нет файла или
# сломан --help = fail-closed с внятной ошибкой; тихого bypass нет.
transport_guard() {
  local tool p
  for tool in lint_letter.py mandate_number.py; do
    p="$SELF_DIR/$tool"
    [[ -r "$p" ]] || fail "transport hook: missing $tool ($p) — письмо не отправлено" 2
    python3 "$p" --help >/dev/null 2>&1 \
      || fail "transport hook: broken $tool ($p) --help rc!=0 — письмо не отправлено" 2
  done
}

# cmd_send --to SID --from SID [--title T] [--ref R] (--file F | --text MSG)
cmd_send() {
  # self-check транспорта до любой отправки: битый хук = отказ, не письмо.
  transport_guard
  local to="" from="" title="" ref="" text="" src="" use_stdin=0
  local task_mode=0 deadline_min=15 expect="письмо с исполнением"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --to) to="$2"; shift 2 ;;
      --from) from="$2"; shift 2 ;;
      --title) title="$2"; shift 2 ;;
      --ref) ref="$2"; shift 2 ;;
      --file) src="$2"; shift 2 ;;
      --stdin) use_stdin=1; shift ;;
      --text) text="$2"; shift 2 ;;
      --task) task_mode=1; shift ;;
      --deadline) deadline_min="$2"; shift 2 ;;
      --expect) expect="$2"; shift 2 ;;
      *) fail "send: unknown option '$1'" 1 ;;
    esac
  done
  [[ -n "$to" && -n "$from" ]] || fail "send: --to and --from are required" 1
  local sources=0
  [[ -n "$text" ]] && sources=$((sources + 1))
  [[ -n "$src" ]] && sources=$((sources + 1))
  [[ "$use_stdin" -eq 1 ]] && sources=$((sources + 1))
  [[ "$sources" -le 1 ]] || fail "send: --text / --file / --stdin — only one source" 1
  if [[ -n "$text" ]]; then
    case "$text" in
      *'`'*|*'$('*|*'${'*)
        echo "ship-mail: ВНИМАНИЕ — в --text есть подстановки shell (\` , \$( , \${):" >&2
        echo "  оболочка могла вырезать часть текста до вызова скрипта." >&2
        echo "  Текст письма с разметкой/переменными передавай через --file или --stdin." >&2
        ;;
    esac
  fi
  if [[ -z "$text" && -z "$src" && "$use_stdin" -eq 0 ]]; then
    fail "send: --text, --file or --stdin required" 1
  fi

  registry_check "$to" "recipient"
  registry_check "$from" "sender"

  # Линт и запись номера мандата читают тело с диска: --text/stdin сначала
  # уходит во временный файл, --file остаётся на месте.
  local body_file="" body_tmp=0 body mandate_no
  if [[ "$use_stdin" -eq 1 ]]; then
    body_file="$(mktemp)"
    body_tmp=1
    cat > "$body_file"
  elif [[ -n "$src" ]]; then
    [[ -r "$src" ]] || fail "source file not readable: $src" 2
    body_file="$src"
  else
    body_file="$(mktemp)"
    body_tmp=1
    printf '%s\n' "$text" > "$body_file"
  fi
  # title: явный --title перекрывает файл; иначе — из frontmatter письма.
  # Без этого 1605 писем из 5302 ушли как «letter» (ЦУ 11.12): заголовок
  # в теле был, а в шапке доставки — дефолт.
  if [[ -z "$title" && -n "$body_file" ]]; then
    title="$(frontmatter_field "$body_file" title)"
  fi
  title="${title:-letter}"

  mandate_no="$(python3 "$SELF_DIR/mandate_number.py" extract --file "$body_file")"
  if ! python3 "$SELF_DIR/lint_letter.py" --file "$body_file" \
      --type "Letter" --title "$title" --ref "$ref" \
      --from "$from" --to "$to"; then
    [[ "$body_tmp" -eq 1 ]] && rm -f "$body_file"
    fail "lint не пройден — письмо не отправлено" 2
  fi
  body="$(cat "$body_file")"

  # Idempotency: same body + sender + day = same id (as peer-comms letter.sh).
  local id ts dir fname tmpf
  id="$(printf '%s' "$body$from$(date +%F)" | sha256sum | cut -d' ' -f1)"
  id="${id:0:12}"
  ts="$(date +%Y-%m-%dT%H:%M:%S%:z)"
  dir="$(inbox_dir "$to")"
  mkdir -p "$dir/read"
  if compgen -G "$dir/*_${id}__*" >/dev/null || compgen -G "$dir/read/*_${id}__*" >/dev/null; then
    fail "duplicate letter id=$id (same body+sender+day already delivered)" 3
  fi

  fname="$(date +%Y%m%dT%H%M%S)_${id}__${from}.md"
  tmpf="$dir/.tmp.$$"
  {
    printf -- '---\n'
    printf 'type: Letter\n'
    printf 'from: %s\n' "$from"
    printf 'to: %s\n' "$to"
    printf 'title: '
    yaml_str "$title"
    printf '\n'
    if [[ -n "$ref" ]]; then
      printf 'ref: '
      yaml_str "$ref"
      printf '\n'
    fi
    printf 'ts: %s\n' "$ts"
    printf 'id: %s\n' "$id"
    printf -- '---\n'
    printf '%s\n' "$body"
  } > "$tmpf"
  mv "$tmpf" "$dir/$fname"
  [[ "$body_tmp" -eq 1 ]] && rm -f "$body_file"
  # Журнал отправки: append-only, меты-only (без тела/темы). Нужен для
  # базового среза «кто кому что отправил», когда копии есть только у адресата.
  mkdir -p "$(dirname "$SENT_LOG")"
  if ! python3 - "$ts" "$from" "$to" "$ref" "$id" >> "$SENT_LOG" <<'PY'
import json, sys
ts, sender, recipient, ref, mid = sys.argv[1:6]
print(json.dumps({
    "ts": ts, "from": sender, "to": recipient,
    "ref": ref, "id": mid,
}, ensure_ascii=False))
PY
  then
    echo "ship-mail: WARN — письмо доставлено, но журнал отправки не записан: $SENT_LOG" >&2
  fi
  if [[ -n "$mandate_no" ]]; then
    if ! python3 "$SELF_DIR/mandate_number.py" record \
        --number "$mandate_no" --id "$id" --from "$from"; then
      echo "ship-mail: WARN — письмо доставлено, но номер мандата не записан: $mandate_no" >&2
    fi
  fi
  echo "DELIVERED $dir/$fname"
  # Канон доставки (Р-120): письмо-задание автоматически встаёт в очередь дел
  # адресата — строка-ожидание с дедлайном (по умолчанию 15 минут).
  if [[ "$task_mode" -eq 1 ]]; then
    # У-7: одно дело (ref+адресат) — одна строка. Повтор не плодит вторую,
    # адресат не получает двойной пинок; вывод waits.py различает исход.
    local q_out
    q_out="$(python3 "$SELF_DIR/waits.py" add --owe "$to" \
      --what "задание: $expect [письмо $id]" --by "$from" --type mandate \
      --return-condition "$expect" --ttl-minutes "$deadline_min" \
      --deadline-minutes "$((deadline_min * 2))" --ref "${ref:-task}" 2>&1)" || true
    if [[ "$q_out" == WAIT-SKIP* ]]; then
      echo "TASK-QUEUE: ${q_out#WAIT-SKIP }"
    elif [[ "$q_out" == WAIT\ * ]]; then
      echo "TASK-QUEUE: строка-ожидание создана (дедлайн ${deadline_min}м)"
    fi
  fi
}

# Unread letters of a session, sorted, one path per line (glob-safe).
unread_files() {
  local dir
  dir="$(inbox_dir "$1")"
  [[ -d "$dir" ]] || return 0
  find "$dir" -maxdepth 1 -type f -name '*.md' | sort
}

frontmatter_field() {
  # $1=file, $2=field. Значение может быть в кавычках — снимаем обрамляющие,
  # иначе yaml_str заквотирует второй раз ("\"Заголовок\"").
  local v
  v="$(sed -n "s/^$2: //p" "$1" | head -1)"
  v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
  printf '%s\n' "$v"
}

cmd_inbox() {
  local sid="$1" count=0 f from title
  sid_sane "$sid" || fail "'$sid' is not a session id" 1
  while IFS= read -r f; do
    count=$((count + 1))
  done < <(unread_files "$sid")
  echo "unread: $count"
  # --- Карта почты (канон Р-117): авторы + срез «важное» — компактной строкой.
  # Тяжёлый срез идёт отдельно: tools/ship-mail/authors.py [--important|--measure].
  if [ -x "$(command -v python3)" ]; then
    python3 "$SELF_DIR/authors.py" --measure 2>/dev/null | head -2 || true
    # Снято ack-пачкой: число факта, не догадка (ЦУ 11.12). Пачка = записи
    # acks.jsonl с одинаковой секундой; письмо могло быть снято и не прочитано.
    python3 "$SELF_DIR/acks-batch.py" 2>/dev/null || true
  fi
  while IFS= read -r f; do
    from="$(frontmatter_field "$f" from)"
    title="$(frontmatter_field "$f" title)"
    id="$(frontmatter_field "$f" id)"
    printf '%s  id=%s  from=%s  title=%s\n' "$(basename "$f")" "${id:-?}" "${from:-?}" "${title:-?}"
  done < <(unread_files "$sid")
  # --- «Активное ожидание» (слово владельца 2026-10-27): пустое ожидание
  # дольше TTL = дефект. Блок просроченного показывается при каждом inbox.
  if [ -x "$(command -v python3)" ] && [ -f "$MAIL_HOME/waits.jsonl" ]; then
    python3 "$SELF_DIR/waits.py" overdue 2>/dev/null | rg 'ПРОСРОЧЕНО|WAITS-OVERDUE' || true
  fi
  # --- STITCH (Р-092): ответ без пришивки — отдельной строкой, не просрочка.
  if [ -x "$(command -v python3)" ] && [ -f "$MAIL_HOME/waits-done.jsonl" ]; then
    python3 "$SELF_DIR/waits.py" stitch-report 2>/dev/null | rg 'ОТВЕТ БЕЗ ПРИШИВКИ' || true
  fi
}

cmd_show() {
  local sid="$1" want="${2:-}" f first=0
  sid_sane "$sid" || fail "'$sid' is not a session id" 1
  if [[ -n "$want" ]]; then
    local dir fpath
    dir="$(inbox_dir "$sid")"
    fpath="$dir/$want"
    [[ -f "$fpath" ]] || fail "no such letter: $want" 2
    cat "$fpath"
    return 0
  fi
  while IFS= read -r f; do
    if [[ $first -eq 1 ]]; then echo; fi
    echo "===== $(basename "$f")"
    cat "$f"
    first=1
  done < <(unread_files "$sid")
  # --- «Активное ожидание» (правило №6 waits): просроченные ожидания
  # показываются в каждом inbox — телеметрия без жизненного цикла = дефект.
  if [ -f "$MAIL_HOME/waits.jsonl" ]; then
    python3 "$SELF_DIR/waits.py" overdue 2>/dev/null \
      | rg 'ПРОСРОЧЕНО|WAITS-OVERDUE' || true
  fi
  # --- STITCH (Р-092): ответ без пришивки — отдельной строкой, не просрочка.
  if [ -f "$MAIL_HOME/waits-done.jsonl" ]; then
    python3 "$SELF_DIR/waits.py" stitch-report 2>/dev/null \
      | rg 'ОТВЕТ БЕЗ ПРИШИВКИ' || true
  fi
}

# Первая содержательная строка письма (после YAML-шапки), обрезана до 80.
# Нужна ack-у: снятие обязано оставлять свидетельство о том, ЧТО снято.
# Условия ЦУ 12.12: (1) секретоподобное не печатается — вместо него «—»;
# (2) формат «ACK <n>: <строка>» — парсить ACK <n> как префикс, не равенство.
first_meaningful_line() {
  local line
  line="$(awk '
    BEGIN { infm = 0 }
    /^---[[:space:]]*$/ { infm = !infm; next }
    {
      if (infm || !NF) next
      low = tolower($0)
      if (low ~ /^(test|probe|control):[ \t]*(true|false)[ \t]*$/) next
      if (low ~ /^type:[ \t]*letter[ \t]*$/) next
      if (low ~ /^(from|to):[ \t]*ses_[a-z0-9]+/) next
      if (low ~ /^ts:[ \t]*"?[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]/) next
      if (low ~ /^id:[ \t]*"?[0-9a-f]+/) next
      if (low ~ /^(ref|title):[ \t]*"/) next
      sub(/^[[:space:]]+/, ""); print substr($0, 1, 80); exit
    }
  ' "$1" 2>/dev/null)"
  if printf '%s' "$line" | rg -qi '(^|[^a-z0-9])sk-[a-z0-9]|akia[0-9a-z]{12,}|ghp_[a-z0-9]{20,}|[a-z0-9_]*_key=|eyj[a-z0-9_-]{10,}\.'; then
    echo "—"
  else
    printf '%s\n' "$line"
  fi
}

cmd_ack() {
  local sid="$1" what="$2" dir f moved=0 ids=""
  sid_sane "$sid" || fail "'$sid' is not a session id" 1
  dir="$(inbox_dir "$sid")"
  mkdir -p "$dir/read"
  if [[ "$what" == "all" ]]; then
    while IFS= read -r f; do
      mv "$f" "$dir/read/$(basename "$f")"
      moved=$((moved + 1))
      ids="$ids $(basename "$f")"
    done < <(unread_files "$sid")
  else
    [[ -f "$dir/$what" ]] || fail "no such letter: $what" 2
    mv "$dir/$what" "$dir/read/$what"
    moved=1
    ids=" $what"
  fi
  # Факт снятия на диске (переживает смерть хода: пинг-письмо-снято-отчёта-нет)
  local stamp; stamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if printf '{"ts":"%s","sid":"%s","moved":%d,"letters":"%s"}\n' \
    "$stamp" "$sid" "$moved" "${ids# }" \
    >> "$HOME/.local/state/ship-mail/acks.jsonl" 2>/dev/null; then
    # Свидетельство снятия — не «1», а первая содержательная строка письма
    # (со-ревью УАС 12.12: массовое действие стирает свидетельство о каждом
    # объекте; «ACK 1» не доказывает, что было прочитано).
    if [[ "$moved" -eq 1 ]]; then
      local snip; snip="$(first_meaningful_line "$dir/read/${ids# }")"
      echo "ACK 1: ${snip:-—}"
    else
      echo "ACK $moved"
      local name
      for name in $ids; do
        echo "  $name: $(first_meaningful_line "$dir/read/$name" || true)"
      done
    fi
  else
    # Письмо снято, но след в журнале не записался. Код 5 (мандат ЦУ 10.12):
    # скрипт читает код, а не текст, — «успех без evidence» недопустим.
    # Двойного снятия не будет: файла в inbox/ уже нет, повтор даст rc=2
    # («no such letter»), это проверено.
    # Текст обязан это сказать: «ACK» без оговорки читался бы как полный успех
    # (ЦУ/Spellmaster, заявка №27).
    echo "ACK $moved (письмо снято; след в журнале НЕ записан)"
    return 5
  fi
}

cmd_status() {
  local sid="$1" unread=0 read=0 dir
  sid_sane "$sid" || fail "'$sid' is not a session id" 1
  dir="$(inbox_dir "$sid")"
  while IFS= read -r _; do unread=$((unread + 1)); done < <(unread_files "$sid")
  if [[ -d "$dir/read" ]]; then
    read=$(find "$dir/read" -maxdepth 1 -type f -name '*.md' | wc -l)
  fi
  echo "unread: $unread"
  echo "read: $read"
}

# Verify delivery: letter with id/substring in RECIPIENT inbox (any state).
# After an aborted turn the sender cannot trust "DELIVERED" output — this
# resolves doubt in one command (repair list, ИЦ 2026-10-31, defect 2).
cmd_verify() {
  local to="$1" needle="$2" dir
  dir="$(inbox_dir "$to")"
  [[ -d "$dir" ]] || { echo "НЕ ДОСТАВЛЕНО: ящик $to не существует" >&2; return 1; }
  local hits
  hits="$(find "$dir" -maxdepth 2 -type f -name '*.md' -print0 2>/dev/null \
    | xargs -0 -r grep -l -F -- "$needle" 2>/dev/null | head -1 || true)"
  if [[ -n "$hits" ]]; then
    echo "ДОСТАВЛЕНО $hits"
    return 0
  fi
  echo "НЕ ДОСТАВЛЕНО: письма с '$needle' в ящике $to нет" >&2
  return 1
}

main() {
  case "${1:-}" in
    self-check) shift; transport_guard; echo "TRANSPORT-OK send" ;;
    registry) shift; registry_show ;;
    send) shift; cmd_send "$@" ;;
    verify) shift; [[ -n "${1:-}" && -n "${2:-}" ]] || fail "verify: recipient session id and id|substring required" 1; cmd_verify "$1" "$2" ;;
    inbox) shift; [[ -n "${1:-}" ]] || fail "inbox: session id required" 1; cmd_inbox "$1" ;;
    show) shift; [[ -n "${1:-}" ]] || fail "show: session id required" 1; cmd_show "$@" ;;
    ack) shift; [[ -n "${1:-}" && -n "${2:-}" ]] || fail "ack: session id and filename|all required" 1; cmd_ack "$@" ;;
    status) shift; [[ -n "${1:-}" ]] || fail "status: session id required" 1; cmd_status "$1" ;;
    *) usage ;;
  esac
}

main "$@"
