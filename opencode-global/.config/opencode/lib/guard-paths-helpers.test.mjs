#!/usr/bin/env node
// guard-paths-helpers.test.mjs — offline-тесты гейта путей секретов.
// Запуск: node opencode-global/.config/opencode/lib/guard-paths-helpers.test.mjs
// Только встроенные модули node, без сети. Реальные секреты НЕ читаются:
// проверяются только классификация путей и разбор команд.
//
// Main-guard: тесты идут только при прямом запуске.

import assert from "node:assert/strict"
import { realpathSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { homedir } from "node:os"
import { isSecretPath, normalizePath, pathsFromInput, bashReadsSecret } from "./guard-paths-helpers.js"

const isMain = (() => {
  if (!process.argv[1]) return false
  try {
    return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))
  } catch {
    return false
  }
})()

const tests = []
const test = (name, fn) => tests.push({ name, fn })
const H = homedir()

// --- 1. Классификация путей ------------------------------------------------

test("secret: каталог ~/.secrets целиком", () => {
  assert.equal(isSecretPath(`${H}/.secrets`), true)
  assert.equal(isSecretPath("~/.secrets"), true)
})

test("secret: файл внутри ~/.secrets", () => {
  assert.equal(isSecretPath(`${H}/.secrets/apinex.key`), true)
  assert.equal(isSecretPath("~/.secrets/sub/deep.txt"), true)
  assert.equal(isSecretPath(".secrets/dummy.txt"), true)
})

test("secret: ключи провайдеров и база", () => {
  assert.equal(isSecretPath(`${H}/.local/share/opencode/auth.json`), true)
  assert.equal(isSecretPath(`${H}/.local/share/opencode/opencode.db`), true)
  assert.equal(isSecretPath(`${H}/.config/opencode/service.json`), true)
  assert.equal(isSecretPath(`${H}/.local/state/opencode/service.json`), true)
})

test("secret: tg.env профилей", () => {
  assert.equal(isSecretPath(`${H}/.config/serp-tg/tg.env`), true)
  assert.equal(isSecretPath("~/.config/ssa-tg/tg.env"), true)
})

test("secret: .env, но НЕ .env.example", () => {
  assert.equal(isSecretPath("/home/x/proj/.env"), true)
  assert.equal(isSecretPath("/home/x/proj/.env.local"), true)
  assert.equal(isSecretPath("/home/x/proj/.env.example"), false)
  assert.equal(isSecretPath("/home/x/proj/.env.sample"), false)
  assert.equal(isSecretPath("/home/x/proj/.env.template"), false)
})

test("secret: проектные env-файлы с префиксом имени (b2b, vakhta) — инцидент 22.12", () => {
  assert.equal(isSecretPath("/home/x/proj/data-private/crm/b2b.env"), true)
  assert.equal(isSecretPath("/home/x/proj/data-private/crm/vakhta.env"), true)
  assert.equal(isSecretPath("data-private/crm/b2b.env"), true)
  assert.equal(isSecretPath("/home/x/proj/b2b.env.example"), false)
  assert.equal(isSecretPath("/home/x/proj/env.txt"), false)
  assert.equal(isSecretPath("/home/x/proj/myenv"), false)
})

test("bash: чтение проектного env-файла блокируется", () => {
  assert.equal(bashReadsSecret("cat data-private/crm/b2b.env"), true)
  assert.equal(bashReadsSecret("python3 -c 'open(\"data-private/crm/vakhta.env\")'"), true)
  assert.equal(bashReadsSecret('echo "b2b.env"'), false)
})

test("secret: pem / credentials / ssh", () => {
  assert.equal(isSecretPath("/tmp/a/key.pem"), true)
  assert.equal(isSecretPath("/tmp/a/credentials.json"), true)
  assert.equal(isSecretPath(`${H}/.ssh/id_rsa`), true)
  assert.equal(isSecretPath(`${H}/.ssh/id_ed25519.pub`), true)
})

test("не secret: обычные файлы и каталоги", () => {
  assert.equal(isSecretPath("/etc/hostname"), false)
  assert.equal(isSecretPath(`${H}/dotfiles/tools/bench/model_call.py`), false)
  assert.equal(isSecretPath(`${H}/Projects/OpenCode-Vault/AGENTS.md`), false)
  assert.equal(isSecretPath("/tmp/opencode/extdir-test/dummy.txt"), false)
  assert.equal(isSecretPath(""), false)
  assert.equal(isSecretPath(null), false)
})

test("нормализация: file:// и ~", () => {
  assert.equal(normalizePath(`file://${H}/.secrets/x`), `${H}/.secrets/x`)
  assert.equal(isSecretPath(`file://${H}/.secrets/x`), true)
  assert.equal(normalizePath("~/a/b"), `${H}/a/b`)
})

// --- 2. Поля инструментов --------------------------------------------------

test("read: путь берётся из path", () => {
  const paths = pathsFromInput({ path: "~/.secrets/apinex.key" })
  assert.deepEqual(paths, ["~/.secrets/apinex.key"])
  assert.ok(paths.some(isSecretPath))
})

test("grep: и path, и pattern проверяются", () => {
  const paths = pathsFromInput({ path: `${H}/.secrets`, pattern: "KEY" })
  assert.equal(paths.length, 2)
  assert.ok(paths.some(isSecretPath))
})

test("list/glob: каталог и шаблон", () => {
  assert.ok(pathsFromInput({ directory: "~/.secrets" }).some(isSecretPath))
  assert.ok(pathsFromInput({ glob: "**/.secrets/*" }).some(isSecretPath))
})

test("обычный read: путь не секретный", () => {
  const paths = pathsFromInput({ filePath: "/home/rudra/dotfiles/AGENTS.md" })
  assert.ok(paths.length === 1)
  assert.ok(!paths.some(isSecretPath))
})

test("content не считается путём (нет ложных срабатываний на текст)", () => {
  const paths = pathsFromInput({ filePath: "/tmp/x.md", content: "см. ~/.secrets/apinex.key" })
  assert.deepEqual(paths, ["/tmp/x.md"])
  assert.ok(!paths.some(isSecretPath))
})

// --- 3. bash-команды -------------------------------------------------------

test("bash: cat ~/.secrets/x блокируется", () => {
  assert.equal(bashReadsSecret("cat ~/.secrets/apinex.key"), true)
  assert.equal(bashReadsSecret("sudo cat /home/rudra/.secrets/x"), true)
})

test("bash: ls/find по секретам блокируются (имена — тоже утечка)", () => {
  assert.equal(bashReadsSecret("ls ~/.secrets"), true)
  assert.equal(bashReadsSecret("find ~/.secrets -type f"), true)
})

test("bash: упоминание без чтения разрешено", () => {
  assert.equal(bashReadsSecret('echo "лежит в ~/.secrets/apinex.key"'), false)
  assert.equal(bashReadsSecret("echo '~/.secrets' > /tmp/note.txt"), false)
})

test("bash: auth.json через python/jq блокируется", () => {
  assert.equal(bashReadsSecret("jq . ~/.local/share/opencode/auth.json"), true)
  assert.equal(bashReadsSecret("python3 -c 'import json,sys; json.load(open(\"/home/rudra/.local/share/opencode/auth.json\"))'"), true)
})

test("bash: heredoc с упоминанием пути — не чтение (данные)", () => {
  const body = "read " + "~/.secrets/apinex.key"
  const cmd = "cat > /tmp/opencode/letter.txt <<'EOF'\n" + body + "\nEOF\n"
  assert.equal(bashReadsSecret(cmd), false)
})

test("bash: heredoc интерпретатору — КОД, а не данные (дыра 12.12)", () => {
  const py = "python3 - <<'PY'\nopen('/home/rudra/.local/share/opencode/opencode.db','rb').read()\nPY\n"
  assert.equal(bashReadsSecret(py), true)
  const node = "node - <<'JS'\nconst fs=require('fs');fs.readFileSync('/home/rudra/.secrets/apinex.key')\nJS\n"
  assert.equal(bashReadsSecret(node), true)
  // а письмо через cat по-прежнему не блокируется
  const letter = "cat > /tmp/opencode/l.md <<'EOF'\nпуть ~/.secrets/apinex.key\nEOF\n"
  assert.equal(bashReadsSecret(letter), false)
})

test("bash: обычные команды не задеты", () => {
  assert.equal(bashReadsSecret("git status"), false)
  assert.equal(bashReadsSecret("cat /etc/hostname"), false)
  assert.equal(bashReadsSecret("grep -r TODO src/"), false)
  assert.equal(bashReadsSecret(""), false)
})

// --- runner ---------------------------------------------------------------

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
  console.log(`\nsecrets-guard-helpers tests: ${tests.length - failed}/${tests.length} passed`)
  if (failed > 0) process.exitCode = 1
}
