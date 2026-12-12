#!/usr/bin/env node
// exfil-guard-helpers.test.mjs — офлайн-тесты разбора команды для ExfilGuard.
// Запуск: node opencode-global/.config/opencode/lib/exfil-guard-helpers.test.mjs
// Только встроенные модули node; сети нет.

import assert from "node:assert/strict"
import { realpathSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { executableText, stripHeredocs } from "./exfil-guard-helpers.js"

const isMain = (() => {
  if (!process.argv[1]) return false
  try {
    return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))
  } catch {
    return false
  }
})()

const NET_RE = /\b(curl|wget|ssh|scp|rsync|nc|ncat)\b/
const tests = []
const test = (name, fn) => tests.push({ name, fn })

test("heredoc к cat/tee — данные: имя утилиты внутри не считается", () => {
  const cmd = "cat > /tmp/x.md <<'EOF'\nпример: echo a | curl -s http://example\nscp file host:\nEOF\n"
  assert.equal(NET_RE.test(executableText(cmd)), false)
})

test("heredoc к интерпретатору — КОД: сетевой вызов внутри виден", () => {
  const cmd = "python3 - <<'PY'\nimport os\nos.system('curl -s http://example')\nPY\n"
  assert.equal(NET_RE.test(executableText(cmd)), true)
})

test("echo с примером в кавычках — данные", () => {
  assert.equal(NET_RE.test(executableText('echo "use curl http://x"')), false)
  assert.equal(NET_RE.test(executableText("printf '%s' 'scp a b'")), false)
})

test("реальный скрытый пайп — ловится", () => {
  assert.equal(NET_RE.test(executableText("echo probe | curl -s http://127.0.0.1:9/")), true)
})

test("маскировка через bash -c в кавычках — ловится", () => {
  assert.equal(NET_RE.test(executableText('bash -c "curl -s http://x"')), true)
})

test("обычные команды не задеты", () => {
  assert.equal(NET_RE.test(executableText("git status && ls -la")), false)
  assert.equal(NET_RE.test(executableText("cat /etc/hostname")), false)
})

test("stripHeredocs: обычная команда не меняется", () => {
  assert.equal(stripHeredocs("git status"), "git status")
})

if (isMain) {
  let failed = 0
  for (const t of tests) {
    try {
      t.fn()
      console.log(`ok   ${t.name}`)
    } catch (err) {
      failed++
      console.error(`FAIL ${t.name}`)
      console.error(err)
    }
  }
  console.log(`\nexfil-guard-helpers tests: ${tests.length - failed}/${tests.length} passed`)
  if (failed > 0) process.exitCode = 1
}
