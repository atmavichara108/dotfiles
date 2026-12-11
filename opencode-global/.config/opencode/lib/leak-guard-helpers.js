// leak-guard-helpers.js
// Pure helpers for the leak-guard plugin: collect known secrets from local
// OpenCode storages (password / auth tokens) and redact them from tool
// outputs via exact-match replacement (split/join, no regex). Shared
// between the plugin (~/.config/opencode/plugins/leak-guard.ts) and the
// offline fixture tests (leak-guard-helpers.test.mjs). Runtime deps:
// только node:fs/node:os/node:path, без сети, без побочных эффектов на
// import.
//
// Storages (defaults, override via SECRET_GUARD_PATHS env for tests):
//   1) ~/.config/opencode/service.json    — поле "password"
//   2) ~/.local/share/opencode/auth.json  — все строковые значения
//   3) ~/.local/state/opencode/service.json — поле "password"
//
// Env knobs:
//   SECRET_GUARD_MIN_LENGTH — минимальная длина секрета (default 12);
//   SECRET_GUARD_PATHS      — CSV список путей (override defaults, все
//                             трактуется как "all-strings" для тестов).
//
// Приватность: collected secrets НЕ логируются и не печатаются — только
// длина/количество может появляться в диагностике. Redaction применяется
// к выводимым строкам до отправки модели.
//
// Fail-safe: отсутствующие/битые файлы стораджей не роняют сбор —
// collectKnownSecrets() возвращает [] без throw.

import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync } from "node:fs"
import { createHash } from "node:crypto"
import { dirname } from "node:path"
import { homedir } from "node:os"
import { join } from "node:path"

export const REDACT_REPLACEMENT = "[REDACTED]"
export const DEFAULT_MIN_LENGTH = 12

// Источники секретов. Расширено 2026-12-11 (требование владельца «железная
// и умная защита»): раньше набор знал только три стораджа, поэтому секреты
// из ~/.secrets, ~/.zshrc и tg.env проходили мимо redaction.
//   kind: "json"      — разобрать JSON, взять поле field (password/all-strings)
//         "file"      — содержимое файла: целиком и построчно
//         "envrc"     — shell-rc: строки NAME=value с секретным именем
//         "dir"       — все файлы каталога рекурсивно, как "file"
const SECRET_NAME_RE =
  /(_KEY|_TOKEN|_PAT|_PASSWORD|_PASSWD|_SECRET|_SECRETS|_CREDENTIALS?|_APIKEY|^API_KEY|^ANTHROPIC_API_KEY)$/i

const DEFAULT_SOURCES = [
  { kind: "json", path: join(homedir(), ".config/opencode/service.json"), field: "password" },
  { kind: "json", path: join(homedir(), ".local/share/opencode/auth.json"), field: "all-strings" },
  { kind: "json", path: join(homedir(), ".local/state/opencode/service.json"), field: "password" },
  { kind: "dir", path: join(homedir(), ".secrets"), minLength: 8 },
  { kind: "envrc", path: join(homedir(), ".zshrc") },
  { kind: "envrc", path: join(homedir(), ".zprofile") },
  { kind: "envrc", path: join(homedir(), ".profile") },
  { kind: "envrc", path: join(homedir(), ".bashrc") },
  { kind: "envrc", path: join(homedir(), ".config/serp-tg/tg.env") },
  { kind: "envrc", path: join(homedir(), ".config/ssa-tg/tg.env") },
  { kind: "envrc", path: join(homedir(), ".config/captain-panel/tg.env") },
]

function parsePathsEnv(value) {
  if (typeof value !== "string" || value.trim() === "") return null
  return value
    .split(",")
    .map((p) => ({ path: p.trim(), field: "all-strings" }))
    .filter((e) => e.path.length > 0)
}

function resolveMinLength(opts) {
  if (opts != null && Number.isFinite(opts.minLength) && opts.minLength > 0) {
    return opts.minLength
  }
  const env = process.env.SECRET_GUARD_MIN_LENGTH
  if (env !== undefined) {
    const n = Number(env)
    if (Number.isFinite(n) && n > 0) return n
  }
  return DEFAULT_MIN_LENGTH
}

function extractField(obj, field) {
  if (obj == null || typeof obj !== "object" || Array.isArray(obj)) return []
  if (field === "password") {
    const v = obj.password
    return typeof v === "string" && v.length > 0 ? [v] : []
  }
  if (field === "all-strings") {
    const out = []
    for (const v of Object.values(obj)) {
      if (typeof v === "string" && v.length > 0) out.push(v)
      // Вложенные объекты не обходим: стораджи flat по спеку.
    }
    return out
  }
  return []
}

// Собрать известные секреты из стораджей. Возвращает массив уникальных
// строк длиной >= minLength. Fail-safe: отсутствие/битость файлов → [].
export function collectKnownSecrets(opts = {}) {
  const minLength = resolveMinLength(opts)
  const pathsOverride = parsePathsEnv(process.env.SECRET_GUARD_PATHS)
  let sources
  if (Array.isArray(opts.sources) && opts.sources.length > 0) {
    // opts.sources — для тестов: полные описания источников (kind/path/...).
    sources = opts.sources
  } else if (Array.isArray(opts.paths) && opts.paths.length > 0) {
    // opts.paths — для тестов: каждый путь трактуется как "all-strings".
    sources = opts.paths
      .filter((p) => typeof p === "string" && p.length > 0)
      .map((p) => ({ path: p, field: "all-strings" }))
  } else if (pathsOverride !== null) {
    sources = pathsOverride
  } else {
    sources = DEFAULT_SOURCES
  }
  const seen = new Set()
  const out = []
  const push = (secret, min) => {
    if (typeof secret !== "string") return
    if (secret.length < (min ?? minLength)) return
    if (seen.has(secret)) return
    seen.add(secret)
    out.push(secret)
  }
  for (const src of sources) {
    const kind = src.kind ?? "json"
    try {
      if (kind === "dir") {
        for (const file of listFiles(src.path)) {
          collectFileSecrets(file, push, src.minLength ?? minLength)
        }
        continue
      }
      if (!existsSync(src.path)) continue
      const text = readFileSync(src.path, "utf8")
      if (kind === "file") {
        collectFileSecrets(src.path, push, minLength)
      } else if (kind === "envrc") {
        for (const value of envAssignments(text)) push(value, minLength)
      } else {
        let parsed
        try {
          parsed = JSON.parse(text)
        } catch {
          continue
        }
        for (const secret of extractField(parsed, src.field)) push(secret, minLength)
      }
    } catch {
      // Fail-safe: IO/parse ошибки не роняют сбор.
    }
  }
  // Env-секреты — только в «боевом» наборе (без opts.paths): тесты с явными
  // путями не должны получать примесь окружения.
  const explicit = (Array.isArray(opts.paths) && opts.paths.length > 0) ||
    (Array.isArray(opts.sources) && opts.sources.length > 0)
  if (!explicit && pathsOverride === null) {
    for (const v of collectEnvSecrets(minLength)) push(v, minLength)
  }
  return out
}

function listFiles(dir, depth = 0) {
  const out = []
  if (depth > 3) return out
  let entries
  try {
    entries = readdirSync(dir, { withFileTypes: true })
  } catch {
    return out
  }
  for (const e of entries) {
    const full = join(dir, e.name)
    if (e.isDirectory()) out.push(...listFiles(full, depth + 1))
    else if (e.isFile()) out.push(full)
  }
  return out
}

function collectFileSecrets(file, push, minLength) {
  let text
  try {
    text = readFileSync(file, "utf8")
  } catch {
    return
  }
  const whole = text.trim()
  if (whole.length > 0) push(whole, minLength)
  for (const line of whole.split(/\r?\n/)) {
    const trimmed = line.trim()
    if (trimmed.length > 0) push(trimmed, minLength)
  }
}

// export NAME="value" / NAME=value → value, если имя похоже на секрет.
export function envAssignments(text) {
  const out = []
  if (typeof text !== "string") return out
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim()
    if (line === "" || line.startsWith("#")) continue
    const m = /^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/.exec(line)
    if (!m) continue
    const name = m[1]
    if (!SECRET_NAME_RE.test(name)) continue
    let value = m[2].trim()
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1)
    }
    if (value === "" || value.includes("$")) continue // ссылки на переменные — не значение
    out.push(value)
  }
  return out
}

// Секреты из окружения процесса: имена по тому же признаку.
export function collectEnvSecrets(minLength = DEFAULT_MIN_LENGTH) {
  const out = []
  for (const [name, value] of Object.entries(process.env)) {
    if (typeof value !== "string" || value.length < minLength) continue
    if (!SECRET_NAME_RE.test(name)) continue
    if (value.includes("$")) continue
    out.push(value)
  }
  return out
}

// Exact-match redaction: split/join, без regex. Длинные секреты
// обрабатываются раньше коротких (сортировка по убыванию длины), чтобы
// избежать частичных замен при отношении префикса.
export function redactExact(text, secrets) {
  if (typeof text !== "string" || text.length === 0) return text
  if (!Array.isArray(secrets) || secrets.length === 0) return text
  const ordered = secrets
    .filter((s) => typeof s === "string" && s.length > 0)
    .sort((a, b) => b.length - a.length)
  if (ordered.length === 0) return text
  let out = text
  for (const secret of ordered) {
    out = out.split(secret).join(REDACT_REPLACEMENT)
  }
  return out
}

// --- Обнаружение НЕучтённых секретов в выводе -------------------------------
//
// Требование владельца 11.12: «если секрет всё же просочился мимо набора —
// запись в журнал с путём (не значением), чтобы набор пополнялся».
// Поэтому ищем только ЯВНЫЕ признаки ключей (префиксы провайдеров), а не
// длинные строки вообще: sha256/хеши — обычная работа, их трогать нельзя
// (иначе «умная» защита начнёт ломать бенч и git).
const SECRET_LIKE_PATTERNS = [
  /\bsk-[A-Za-z0-9_-]{16,}\b/g, // OpenAI/Anthropic-подобные
  /\bgh[pousr]_[A-Za-z0-9]{20,}\b/g, // GitHub
  /\bxox[baprs]-[A-Za-z0-9-]{10,}\b/g, // Slack
  /\bAKIA[0-9A-Z]{16}\b/g, // AWS access key id
  /\bAIza[0-9A-Za-z_-]{30,}\b/g, // Google API key
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/g, // JWT
]

export function detectUnlistedSecrets(text, knownSecrets = []) {
  if (typeof text !== "string" || text.length === 0) return []
  const known = new Set(knownSecrets)
  const out = []
  const seen = new Set()
  for (const re of SECRET_LIKE_PATTERNS) {
    const matches = text.match(re)
    if (!matches) continue
    for (const m of matches) {
      if (known.has(m)) continue // уже в наборе — будет вырезан redaction
      if (seen.has(m)) continue
      seen.add(m)
      out.push(describeSecret(m))
    }
  }
  return out
}

// Описание для журнала: БЕЗ значения. Префикс + sha256[:8] + длина.
export function describeSecret(value) {
  const s = String(value)
  const hash = createHash("sha256").update(s).digest("hex").slice(0, 8)
  return {
    prefix: s.slice(0, 4),
    sha8: hash,
    length: s.length,
    kind: s.includes("_") ? s.split("_")[0] + "_" : s.slice(0, 3),
  }
}

export function appendUnlistedJournal(file, entries) {
  if (!Array.isArray(entries) || entries.length === 0) return 0
  try {
    mkdirSync(dirname(file), { recursive: true })
    const lines = entries.map((e) => JSON.stringify({ ts: new Date().toISOString(), ...e }))
    appendFileSync(file, lines.join("\n") + "\n", "utf8")
    return lines.length
  } catch {
    return 0
  }
}

// --- Cache-invalidation helpers (mtime+size snapshot) -----------------------
//
// Чтобы плагин не пересобирал секреты на каждом turn, но и не носил
// устаревший набор после ротации пароля, держим снимок mtime+size по
// каждому source-файлу. Пересбор запускается, когда (a) прошёл хотя бы
// minIntervalMs с последней проверки И (b) снимок изменился.
// Ошибки stat не роняют — проблемный путь считается "непрочитанным",
// что триггерит пересбор (fail-safe в сторону более частых чтений).

function statEntry(path) {
  try {
    const st = statSync(path)
    return { mtimeMs: Number(st.mtimeMs) || 0, size: Number(st.size) || 0 }
  } catch {
    return null
  }
}

function buildSnapshot(paths) {
  const m = new Map()
  for (const p of paths) m.set(p, statEntry(p))
  return m
}

function snapshotEqual(a, b) {
  if (a.size !== b.size) return false
  for (const [k, va] of a) {
    const vb = b.get(k)
    if (va === null && vb === null) continue
    if (va === null || vb === null) return false
    if (va.mtimeMs !== vb.mtimeMs || va.size !== vb.size) return false
  }
  return true
}

// Резолвит те же пути, что будет читать collectKnownSecrets — чтобы
// плагин мог строить снимок без дублирования логики.
export function resolveSecretPaths(opts = {}) {
  const pathsOverride = parsePathsEnv(process.env.SECRET_GUARD_PATHS)
  if (Array.isArray(opts.paths) && opts.paths.length > 0) {
    return opts.paths.filter((p) => typeof p === "string" && p.length > 0)
  }
  if (pathsOverride !== null) return pathsOverride.map((s) => s.path)
  const out = []
  for (const src of DEFAULT_SOURCES) {
    out.push(src.path)
    if ((src.kind ?? "json") === "dir") out.push(...listFiles(src.path))
  }
  return out
}

// Stateful collector: кэширует последний набор секретов и перечитывает
// стораджи только когда (a) прошёл minIntervalMs с последней проверки
// и (b) mtime/size какого-то источника изменились. Ошибки не бросаются,
// возвращается предыдущий кэш (или []).
export function createSecretsCollector(opts = {}) {
  const minIntervalMs =
    Number.isFinite(opts.minIntervalMs) && opts.minIntervalMs >= 0
      ? opts.minIntervalMs
      : 5000
  const collectOpts = { paths: opts.paths, minLength: opts.minLength }
  const paths = resolveSecretPaths(collectOpts)
  let cachedSecrets = null
  let cachedSnapshot = null
  let lastCheckTs = 0

  function refresh() {
    const now = Date.now()
    if (cachedSecrets !== null && now - lastCheckTs < minIntervalMs) {
      return cachedSecrets
    }
    lastCheckTs = now
    const snap = buildSnapshot(paths)
    if (cachedSnapshot !== null && snapshotEqual(cachedSnapshot, snap)) {
      return cachedSecrets ?? []
    }
    cachedSnapshot = snap
    try {
      cachedSecrets = collectKnownSecrets(collectOpts)
    } catch {
      cachedSecrets = []
    }
    return cachedSecrets ?? []
  }

  return {
    getSecrets: refresh,
    invalidate() {
      cachedSnapshot = null
      lastCheckTs = 0
    },
  }
}

// Auto-discovery guard (конвенция lib/): callable default без побочных
// эффектов, чтобы каталог lib/ мог грузиться как pseudo-plugin.
export default Object.assign(async () => ({}), {
  REDACT_REPLACEMENT,
  DEFAULT_MIN_LENGTH,
  collectKnownSecrets,
  collectEnvSecrets,
  detectUnlistedSecrets,
  describeSecret,
  appendUnlistedJournal,
  envAssignments,
  redactExact,
  resolveSecretPaths,
  createSecretsCollector,
})
