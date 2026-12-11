#!/usr/bin/env node
// leak-guard-helpers.test.mjs — offline fixture-тесты leak-guard.
// Запуск: node opencode-global/.config/opencode/lib/leak-guard-helpers.test.mjs
// Только встроенные модули node (assert/fs/path/url), без сети и внешних
// зависимостей. Пишет ТОЛЬКО во временные fixture-пути /tmp/opencode/
// leak-guard-test-* — реальные стораджи НЕ читаются.
//
// Все "секреты" ниже — ФИКТИВНЫЕ, только для проверки redaction.
//
// Main-guard: тесты выполняются только при прямом запуске (`node <file>`).
// При auto-discovery-импорте (если lib/ грузится как каталог плагинов)
// модуль безвреден: callable default-экспорт и ноль побочных эффектов —
// та же конвенция, что у остальных модулей lib/.

import assert from "node:assert/strict"
import {
  existsSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  utimesSync,
  writeFileSync,
} from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import {
  appendUnlistedJournal,
  collectEnvSecrets,
  collectKnownSecrets,
  createSecretsCollector,
  detectUnlistedSecrets,
  envAssignments,
  redactExact,
} from "./leak-guard-helpers.js"

const isMain = (() => {
  if (!process.argv[1]) return false
  try {
    return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))
  } catch {
    return false
  }
})()

// --- fixture-пути (только /tmp/opencode/...) ---------------------------------

let tmpRoot
function tmp() {
  if (tmpRoot === undefined) {
    tmpRoot = join(
      "/tmp/opencode",
      `leak-guard-test-${process.pid}-${Date.now()}`,
    )
    rmSync(tmpRoot, { recursive: true, force: true })
    mkdirSync(tmpRoot, { recursive: true })
  }
  return tmpRoot
}

const tests = []
function test(name, fn) {
  tests.push({ name, fn })
}

function writeFixture(filename, payload) {
  const dir = join(tmp(), "storages")
  mkdirSync(dir, { recursive: true })
  const p = join(dir, filename)
  writeFileSync(p, JSON.stringify(payload), "utf8")
  return p
}

function withEnv(overrides, fn) {
  const prev = Object.create(null)
  for (const [k, v] of Object.entries(overrides)) {
    prev[k] = process.env[k]
    if (v === undefined) delete process.env[k]
    else process.env[k] = v
  }
  try {
    return fn()
  } finally {
    for (const [k, v] of Object.entries(prev)) {
      if (v === undefined) delete process.env[k]
      else process.env[k] = v
    }
  }
}

// --- 1. Сбор секретов -------------------------------------------------------

test("collect: password field is collected", () => {
  const p = writeFixture("svc-password.json", {
    password: "SUPER_SECRET_PASSWORD_12345",
    other: "keep",
  })
  const secrets = collectKnownSecrets({ paths: [p] })
  assert.ok(secrets.includes("SUPER_SECRET_PASSWORD_12345"))
  assert.ok(!secrets.includes("keep")) // non-string filter не применим, но "keep" короткий (4 < 12)
})

test("collect: all string values from auth-like storage", () => {
  const p = writeFixture("auth.json", {
    provider: "openai",
    api_key: "FAKE_LONG_API_KEY_VALUE_99",
    auth: "LONG_BEARER_TOKEN_VALUE_XYZ",
  })
  const secrets = collectKnownSecrets({ paths: [p], minLength: 6 })
  // "openai" (6) — попадает при minLength=6
  assert.ok(secrets.includes("openai"))
  assert.ok(secrets.includes("FAKE_LONG_API_KEY_VALUE_99"))
  assert.ok(secrets.includes("LONG_BEARER_TOKEN_VALUE_XYZ"))
})

test("collect: missing storages → [] (no throw)", () => {
  const secrets = collectKnownSecrets({
    paths: [join(tmp(), "nonexistent-1.json"), join(tmp(), "nonexistent-2.json")],
  })
  assert.deepEqual(secrets, [])
})

test("collect: malformed JSON in a storage → skipped (no throw)", () => {
  const dir = join(tmp(), "broken")
  mkdirSync(dir, { recursive: true })
  const p = join(dir, "broken.json")
  writeFileSync(p, "{not valid json at all", "utf8")
  const secrets = collectKnownSecrets({ paths: [p] })
  assert.deepEqual(secrets, [])
})

test("collect: min-length filter excludes short values", () => {
  const p = writeFixture("mixed.json", { a: "SHORT", b: "LONG_ENOUGH_SECRET_12345678" })
  const withDefault = collectKnownSecrets({ paths: [p], minLength: 12 })
  assert.ok(!withDefault.includes("SHORT"))
  assert.ok(withDefault.includes("LONG_ENOUGH_SECRET_12345678"))
  const withLow = collectKnownSecrets({ paths: [p], minLength: 3 })
  assert.ok(withLow.includes("SHORT"))
  assert.ok(withLow.includes("LONG_ENOUGH_SECRET_12345678"))
})

test("collect: dedupes same secret from multiple storages", () => {
  const secret = "SAME_SECRET_ACROSS_FILES_X"
  const p1 = writeFixture("dup-1.json", { password: secret })
  const p2 = writeFixture("dup-2.json", { token: secret })
  const secrets = collectKnownSecrets({ paths: [p1, p2] })
  assert.equal(secrets.filter((s) => s === secret).length, 1)
})

test("collect: env SECRET_GUARD_PATHS overrides defaults", () => {
  const secret = "ENV_GUARD_PATHS_TEST_SECRET"
  const p = writeFixture("env-test.json", { key: secret })
  const r = withEnv({ SECRET_GUARD_PATHS: p, SECRET_GUARD_MIN_LENGTH: "6" }, () =>
    collectKnownSecrets(),
  )
  assert.ok(r.includes(secret))
})

test("collect: env SECRET_GUARD_MIN_LENGTH is respected", () => {
  const secret = "TWELVECHARS1" // 12 символов
  const p = writeFixture("env-min.json", { v: secret })
  const excluded = withEnv({ SECRET_GUARD_MIN_LENGTH: "13" }, () =>
    collectKnownSecrets({ paths: [p] }),
  )
  assert.ok(!excluded.includes(secret))
  const included = withEnv({ SECRET_GUARD_MIN_LENGTH: "12" }, () =>
    collectKnownSecrets({ paths: [p] }),
  )
  assert.ok(included.includes(secret))
})

test("collect: defaults do not throw even if real storages are absent", () => {
  // Без fixture — просто вызываем с дефолтами. Если какой-то сторадж
  // отсутствует, это НЕ должно бросать.
  const secrets = collectKnownSecrets()
  assert.ok(Array.isArray(secrets))
})

// --- 2. Exact redaction -----------------------------------------------------

test("redactExact: known secret is replaced with [REDACTED]", () => {
  const secret = "SUPER_SECRET_VALUE_12345"
  const p = writeFixture("svc1.json", { password: secret })
  const secrets = collectKnownSecrets({ paths: [p] })
  assert.equal(redactExact(`used ${secret} here`, secrets), "used [REDACTED] here")
})

test("redactExact: multiple occurrences are all replaced", () => {
  const secret = "MULTI_OCCURRENCE_SECRET_X"
  const p = writeFixture("multi.json", { password: secret })
  const secrets = collectKnownSecrets({ paths: [p] })
  assert.equal(
    redactExact(`${secret} and ${secret} again`, secrets),
    "[REDACTED] and [REDACTED] again",
  )
})

test("redactExact: similar-but-not-matching string is untouched", () => {
  const secret = "EXACT_PASSWORD_0000001"
  const p = writeFixture("svc2.json", { password: secret })
  const secrets = collectKnownSecrets({ paths: [p] })
  const similar = "EXACT_PASSWORD_0000002" // отличается последним символом
  assert.equal(redactExact(`x ${similar} y`, secrets), `x ${similar} y`)
  // И префикс секрета — тоже не матчится (точное сравнение).
  const prefix = secret.slice(0, -2)
  assert.equal(redactExact(`x ${prefix} y`, secrets), `x ${prefix} y`)
})

test("redactExact: JSON string stays valid after redaction", () => {
  const secret = "AUTH_JSON_SECRET_VALUE_X"
  const p = writeFixture("auth.json", { key: secret })
  const secrets = collectKnownSecrets({ paths: [p] })
  const original = JSON.stringify({ password: secret, message: "hello", count: 42 })
  const redacted = redactExact(original, secrets)
  // redacted должен остаться валидным JSON: secret — строка, [REDACTED] —
  // строка, замена в JSON-строковом значении не ломает структуру.
  const parsed = JSON.parse(redacted)
  assert.equal(parsed.password, "[REDACTED]")
  assert.equal(parsed.message, "hello")
  assert.equal(parsed.count, 42)
})

test("redactExact: two secrets with prefix relationship — longer wins first", () => {
  const short = "ABCDEFGH1234"
  const long = "ABCDEFGH1234_EXTENDED"
  const p = writeFixture("two.json", { a: short, b: long })
  const secrets = collectKnownSecrets({ paths: [p], minLength: 6 })
  assert.ok(secrets.includes(short))
  assert.ok(secrets.includes(long))
  // Длинный должен замениться целиком, не частично.
  const out = redactExact(`x ${long} y ${short} z`, secrets)
  assert.equal(out, "x [REDACTED] y [REDACTED] z")
})

test("redactExact: empty secrets list → text unchanged", () => {
  assert.equal(redactExact("hello world", []), "hello world")
  assert.equal(redactExact("hello world", null), "hello world")
})

test("redactExact: non-string input → returned as-is", () => {
  assert.equal(redactExact("", ["x"]), "")
  assert.equal(redactExact(null, ["x"]), null)
  assert.equal(redactExact(undefined, ["x"]), undefined)
})

// --- 3. Rotation / cache invalidation (createSecretsCollector) --------------
//
// Проверяем, что collector инвалидирует кэш при изменении mtime/size
// исходных файлов (ротация пароля). Чтобы не зависеть от wall-clock и
// granularity ФС, используем minIntervalMs: 0 и utimesSync для явного
// сдвига mtime fixture.

test("collector: rebuilds secret set after source file rotation", () => {
  const p = writeFixture("rotate-1.json", { password: "OLD_FAKE_PASSWORD_00001" })
  const collector = createSecretsCollector({ paths: [p], minIntervalMs: 0 })
  const first = collector.getSecrets()
  assert.ok(first.includes("OLD_FAKE_PASSWORD_00001"))

  // Overwrite with a different secret and bump mtime to the future so
  // any FS timestamp granularity is covered.
  const newSecret = "NEW_FAKE_PASSWORD_00002"
  writeFileSync(p, JSON.stringify({ password: newSecret }), "utf8")
  const future = Date.now() / 1000 + 60
  utimesSync(p, future, future)

  const second = collector.getSecrets()
  assert.ok(second.includes(newSecret), "new secret must be present after rotation")
  assert.ok(
    !second.includes("OLD_FAKE_PASSWORD_00001"),
    "old secret must disappear after rotation",
  )
})

test("collector: redacts new secret after rotation (end-to-end)", () => {
  const p = writeFixture("rotate-redact.json", { password: "FAKE_ROTATE_OLD_0001" })
  const collector = createSecretsCollector({ paths: [p], minIntervalMs: 0 })
  collector.getSecrets()

  const newSecret = "FAKE_ROTATE_NEW_00002"
  writeFileSync(p, JSON.stringify({ password: newSecret }), "utf8")
  const future = Date.now() / 1000 + 60
  utimesSync(p, future, future)

  const secrets = collector.getSecrets()
  const out = redactExact(`used ${newSecret} here`, secrets)
  assert.equal(out, "used [REDACTED] here")
})

test("collector: respects minIntervalMs debounce (no re-read within window)", () => {
  const p = writeFixture("debounce.json", { password: "FAKE_DEBOUNCE_FIRST_01" })
  const collector = createSecretsCollector({ paths: [p], minIntervalMs: 60_000 })

  const first = collector.getSecrets()
  assert.ok(first.includes("FAKE_DEBOUNCE_FIRST_01"))

  // Rewrite + bump mtime; within the 60s window the collector must
  // return the cached set and NOT pick up the new secret.
  writeFileSync(p, JSON.stringify({ password: "FAKE_DEBOUNCE_SECOND_2" }), "utf8")
  const future = Date.now() / 1000 + 60
  utimesSync(p, future, future)

  const second = collector.getSecrets()
  assert.ok(second.includes("FAKE_DEBOUNCE_FIRST_01"))
  assert.ok(!second.includes("FAKE_DEBOUNCE_SECOND_2"))
})

test("collector: invalidate() forces re-read regardless of interval", () => {
  const p = writeFixture("invalidate.json", { password: "FAKE_BEFORE_INVALIDATE_1" })
  const collector = createSecretsCollector({ paths: [p], minIntervalMs: 60_000 })
  assert.ok(collector.getSecrets().includes("FAKE_BEFORE_INVALIDATE_1"))

  writeFileSync(p, JSON.stringify({ password: "FAKE_AFTER_INVALIDATE_01" }), "utf8")
  const future = Date.now() / 1000 + 60
  utimesSync(p, future, future)

  collector.invalidate()
  const refreshed = collector.getSecrets()
  assert.ok(refreshed.includes("FAKE_AFTER_INVALIDATE_01"))
})

// --- 3. Новые источники (2026-12-11, требование владельца) ------------------

function writeTextFixture(rel, text) {
  const p = join(tmp(), rel)
  mkdirSync(join(p, ".."), { recursive: true })
  writeFileSync(p, text, "utf8")
  return p
}

test("envrc: export NAME_KEY=value собирается, обычные переменные — нет", () => {
  const p = writeTextFixture("rc/.zshrc", [
    "# комментарий",
    'export OPENCODE_TEST_KEY="FAKE_RC_SECRET_VALUE_1"',
    "export PATH=/usr/bin:/bin",
    "export NOT_A_SECRET_NAME=visible_value",
    'export SHORT_KEY="abc"',
  ].join("\n"))
  const secrets = collectKnownSecrets({ sources: [{ kind: "envrc", path: p }] })
  assert.ok(secrets.includes("FAKE_RC_SECRET_VALUE_1"))
  assert.ok(!secrets.includes("visible_value"))
  assert.ok(!secrets.includes("/usr/bin:/bin"))
})

test("dir: секреты из каталога .secrets (файл целиком и строки)", () => {
  const dir = join(tmp(), "secretdir")
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, "one.key"), "FAKE_SECRET_FROM_DIR_01", "utf8")
  mkdirSync(join(dir, "sub"))
  writeFileSync(join(dir, "sub", "two"), "line-a-SECRET-0001\nline-b-SECRET-0002", "utf8")
  const secrets = collectKnownSecrets({ sources: [{ kind: "dir", path: dir, minLength: 8 }] })
  assert.ok(secrets.includes("FAKE_SECRET_FROM_DIR_01"))
  assert.ok(secrets.includes("line-a-SECRET-0001"))
  assert.ok(secrets.includes("line-b-SECRET-0002"))
})

test("envrc: парсер не берёт ссылки на переменные", () => {
  const values = envAssignments('export MY_KEY="$OTHER_VALUE"\nexport HIS_KEY=plain_secret_value')
  assert.deepEqual(values, ["plain_secret_value"])
})

test("env: секреты окружения по имени (и только они)", () => {
  return withEnv({ INV_TEST_TOKEN: "FAKE_ENV_TOKEN_123456", INV_TEST_PLAIN: "not_a_secret_value" }, () => {
    const found = collectEnvSecrets(8)
    assert.ok(found.includes("FAKE_ENV_TOKEN_123456"))
    assert.ok(!found.includes("not_a_secret_value"))
  })
})

// --- 4. Инвариант «секрет не попадает в контекст» --------------------------

test("инвариант: 5 секретов из 5 разных источников вырезаются из любого инструмента", () => {
  const s1 = "SECRET_FROM_AUTH_JSON_0001"
  const s2 = "SECRET_FROM_SERVICE_PASSWORD_02"
  const s3 = "SECRET_FROM_ZSH_KEY_0000003"
  const s4 = "SECRET_FROM_SECRETS_DIR_0004"
  const s5 = "SECRET_FROM_TG_ENV_0000005"

  const auth = writeFixture("inv-auth.json", { api_key: s1 })
  const svc = writeTextFixture("inv/service.json", JSON.stringify({ password: s2 }))
  const rc = writeTextFixture("inv/rc", `export INV_TEST_TOKEN="${s3}"\n`)
  const dir = join(tmp(), "inv-secrets")
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, "f"), s4, "utf8")
  const tg = writeTextFixture("inv/tg.env", `TG_BOT_TOKEN=${s5}\n`)

  const secrets = collectKnownSecrets({
    sources: [
      { kind: "json", path: auth, field: "all-strings" },
      { kind: "json", path: svc, field: "password" },
      { kind: "envrc", path: rc },
      { kind: "dir", path: dir, minLength: 8 },
      { kind: "envrc", path: tg },
    ],
  })
  for (const s of [s1, s2, s3, s4, s5]) assert.ok(secrets.includes(s), `не собран ${s}`)

  // Имитация выводов разных инструментов: read, bash, grep, MCP, webfetch.
  const outputs = [
    `read: ${s1}\n${s2}`,
    `bash: $ echo ${s3}`,
    `grep: ${s4} matches`,
    `mcp: {"token":"${s5}"}`,
    `webfetch: page said ${s1} and ${s5}`,
  ]
  for (const text of outputs) {
    const redacted = redactExact(text, secrets)
    for (const s of [s1, s2, s3, s4, s5]) {
      assert.ok(!redacted.includes(s), `секрет остался в выводе: ${text.slice(0, 20)}`)
    }
  }
})

test("инвариант: обычный текст не меняется (ложных срабатываний 0)", () => {
  const secret = "SECRET_FROM_INVARIANT_0006"
  const p = writeFixture("inv-plain.json", { password: secret })
  const secrets = collectKnownSecrets({ paths: [p] })
  const text = [
    "Инженерный Центр: бенч 37/37 PASS, tools_sha_combined=d5c180fa0232",
    "Модель step-5-preview, задача tools_mid_01, verdict PASS",
    "путь /home/rudra/dotfiles/tools/bench/model_call.py",
  ].join("\n")
  assert.equal(redactExact(text, secrets), text)
})

// --- 5. Неучтённые секреты: журнал без значения ----------------------------

test("detect: ключ с префиксом провайдера найден и описан без значения", () => {
  const text = "получил sk-FAKE1234567890abcdefgh и всё" // secrets-scan:allow (фиктивный ключ для теста)
  const found = detectUnlistedSecrets(text, [])
  assert.equal(found.length, 1)
  assert.equal(found[0].prefix, "sk-F")
  assert.equal(found[0].length, 25)
  assert.equal(found[0].sha8.length, 8)
  assert.ok(!JSON.stringify(found).includes("FAKE1234567890"))
})

test("detect: известный секрет не считается неучтённым", () => {
  const key = "sk-FAKEKNOWNKEY1234567890" // secrets-scan:allow (фиктивный ключ)
  assert.deepEqual(detectUnlistedSecrets(`x ${key} y`, [key]), [])
})

test("detect: sha256/хеши и обычный текст не флагуются (ложных 0)", () => {
  const text = [
    "sha256 9f446cb7f5f4a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a",
    "tools_sha_combined=d5c180fa0232",
    "commit 41cae5e7060fc095ef3eee27c141d6f93d1e7a27",
    "git status, PASS 37/37, модель nvidia/stepfun-ai/step-5-preview",
  ].join("\n")
  assert.deepEqual(detectUnlistedSecrets(text, []), [])
})

test("journal: строки пишутся в файл, значение не попадает", () => {
  const file = join(tmp(), "journal/unlisted.jsonl")
  const entries = detectUnlistedSecrets("ghp_FAKE0123456789ABCDEFGHIJ") // secrets-scan:allow
  assert.equal(entries.length, 1)
  const n = appendUnlistedJournal(file, entries)
  assert.equal(n, 1)
  const text = readFileSync(file, "utf8")
  assert.ok(text.includes('"sha8"'))
  assert.ok(!text.includes("FAKE0123456789"))
})

// --- runner ------------------------------------------------------------------

function run() {
  const failed = []
  for (const { name, fn } of tests) {
    try {
      fn()
    } catch (err) {
      failed.push({ name, err })
    }
  }
  for (const { name, err } of failed) {
    const head = err && err.stack ? err.stack.split("\n").slice(0, 3).join("\n    ") : String(err)
    console.error(`FAIL: ${name}\n    ${head}`)
  }
  const passed = tests.length - failed.length
  console.log(`leak-guard-helpers tests: ${passed}/${tests.length} passed`)
  return failed.length === 0 ? 0 : 1
}

// Auto-discovery guard: callable default, без побочных эффектов.
export default async () => ({})

if (isMain) {
  process.exitCode = run()
  if (tmpRoot !== undefined) rmSync(tmpRoot, { recursive: true, force: true })
}
