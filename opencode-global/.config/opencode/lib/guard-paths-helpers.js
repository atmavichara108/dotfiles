// secrets-guard-helpers.js
// Pure path-classification helpers for the secrets-guard plugin (and the
// offline fixture tests). No side effects on import, only node:path.
//
// Why this exists (defect 2026-12-11, ЦУ P0):
//   `external_directory` rules in opencode.jsonc / agent frontmatter did NOT
//   gate the `read` tool. Two named causes, both reproduced with dummy files
//   (no real secret read):
//     1) an external file is authorized by its CONTAINING DIRECTORY resource
//        (`<dir>/*`), so per-file patterns (`*.pem`, `credentials.json`,
//        `.secrets/*`) can never match that resource;
//     2) glob matching does not descend into dot-directories by default, so
//        `**/.secrets/**` is inert as well.
//   Therefore the gate must run on the actual file path, at tool level, and
//   must not rely on config patterns.
//
// Fail-open on unexpected input shapes (the plugin logs), fail-closed when a
// path is recognized as a secret location.

import { homedir } from "node:os"
import { join } from "node:path"

// Каталоги/файлы, содержимое которых не должно попадать в контекст модели.
// Сравнение — по нормализованному пути, без опоры на имя инструмента.
export const SECRET_ROOTS = [
  join(homedir(), ".secrets"),
  join(homedir(), ".local/share/opencode/auth.json"),
  join(homedir(), ".local/share/opencode/opencode.db"),
  join(homedir(), ".config/opencode/service.json"),
  join(homedir(), ".local/state/opencode/service.json"),
]

// Регулярки по нормализованному пути (на случай относительных путей и ~).
const SECRET_PATH_RES = [
  /(^|\/)\.secrets(\/|$)/, // любой путь внутри каталога .secrets
  /(^|\/)\.local\/share\/opencode\/auth\.json$/, // ключи провайдеров
  /(^|\/)\.local\/share\/opencode\/opencode\.db$/, // credentials в базе
  /(^|\/)opencode\/service\.json$/, // пароль сервиса
  /(^|\/)[^/]*-tg\/tg\.env$/, // telegram-профили
  /(^|\/)[^/]*\.env(\.(?!example|sample|template|dist|md)[^/]*)?$/, // любой *.env (b2b.env, vakhta.env, .env); не .env.example
  /(^|\/)credentials\.json$/, // клиентские секреты
  /(^|\/)[^/]+\.pem$/, // приватные ключи
  /(^|\/)id_(rsa|ed25519|ecdsa|dsa)(\.|$)/, // ssh-ключи
]

// Поля инструментов, которые являются путём (а не содержимым).
export const PATH_INPUT_KEYS = [
  "path",
  "filePath",
  "file_path",
  "file",
  "directory",
  "dir",
  "glob",
  "pattern",
  "target",
  "resource",
]

export function normalizePath(p) {
  if (typeof p !== "string") return ""
  let s = p.trim().replace(/^["']|["']$/g, "")
  if (s === "~") s = homedir()
  else if (s.startsWith("~/")) s = join(homedir(), s.slice(2))
  // file:// URL из некоторых инструментов
  if (s.startsWith("file://")) s = s.slice("file://".length)
  return s
}

export function isSecretPath(p) {
  const s = normalizePath(p)
  if (s === "") return false
  for (const root of SECRET_ROOTS) {
    if (s === root || s.startsWith(root + "/")) return true
  }
  const posix = s.replaceAll("\\", "/")
  return SECRET_PATH_RES.some((re) => re.test(posix))
}

// Собрать все path-подобные значения из input инструмента.
export function pathsFromInput(input) {
  const out = []
  if (input == null || typeof input !== "object") return out
  for (const key of PATH_INPUT_KEYS) {
    const v = input[key]
    if (typeof v === "string" && v.length > 0) out.push(v)
    else if (Array.isArray(v)) for (const item of v) {
      if (typeof item === "string" && item.length > 0) out.push(item)
    }
  }
  return out
}

// Команда bash: ищем токены, похожие на путь секрета. Упоминание без чтения
// (echo пути) разрешено — блокируем только читающие операции.
const READ_VERBS_RE =
  /(^|[;&|]|\bthen\b|\bdo\b)\s*(sudo\s+)?(cat|bat|less|more|head|tail|rg|grep|awk|sed|xxd|strings|cp|mv|ln|tar|zip|unzip|rsync|scp|python3?|perl|node|ruby|php|lua|openssl|jq|yq|diff|find|ls|tree|stat|du|file|source|\.)\b/

export function bashReadsSecret(command) {
  if (typeof command !== "string" || command.length === 0) return false
  // Тело heredoc — ДАННЫЕ, а не команда: письмо или отчёт может упоминать путь
  // секретов. Без вырезания гейт блокировал запись письма о самом гейте
  // (живой случай 11.12). Анализ идёт по самому сценарию, без тел heredoc.
  //
  // ИСКЛЮЧЕНИЕ (найдено владельцем 12.12): если heredoc скармливается
  // интерпретатору (python/node/perl/ruby/php/lua), его тело — КОД, а не данные.
  // Прошлая версия вырезала тело всегда, и `python3 - <<'PY' ... open("~/.local/
  // share/opencode/opencode.db")` проходил мимо гейта. Дырка: гейт видел команду
  // без того, что она на самом деле исполняет.
  const INTERP_HEREDOC = /(^|[;&|]\s*)(sudo\s+)?(python[\d.]*|node|perl|ruby|php|lua)\b[^\n]*<<-?\s*['"]?[A-Za-z_][A-Za-z0-9_]*/
  let cmd = command
  if (!INTERP_HEREDOC.test(command)) {
    for (const marker of ["EOF", "PY", "TXT", "JSON", "MD", "SH"]) {
      const re = new RegExp("<<-?\\s*'?" + marker + "'?[^\\n]*\\n[\\s\\S]*?^\\s*" + marker + "\\s*$", "gm")
      cmd = cmd.replace(re, " ")
    }
  }
  const tokens = cmd.split(/[\s;|&<>()"'=,]+/).filter(Boolean)
  const touches = tokens.some((t) => isSecretPath(t))
  if (!touches) return false
  return READ_VERBS_RE.test(cmd)
}

export default Object.assign(async () => ({}), {
  SECRET_ROOTS,
  PATH_INPUT_KEYS,
  normalizePath,
  isSecretPath,
  pathsFromInput,
  bashReadsSecret,
})
