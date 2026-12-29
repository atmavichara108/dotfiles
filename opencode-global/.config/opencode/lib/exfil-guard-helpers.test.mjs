// node --test exfil-guard-helpers.test.mjs
// Тесты зачистки heredoc для exfil-gate (дефект cu-fix-ic-exfil-heredoc-1229).
import test from "node:test"
import assert from "node:assert"
import { stripHeredocs } from "./exfil-guard-helpers.js"

const NET = /\b(curl|wget|ssh|scp|rsync|nc|ncat)\b/

test("heredoc с deny-правилами — данные, совпадений после зачистки нет", () => {
  const cmd = `cat > /tmp/opencode/rules.md <<'EOF'
# примеры permission-правил
"curl *": deny
"git push*": deny
EOF
echo done`
  const clean = stripHeredocs(cmd)
  assert.ok(!NET.test(clean.replace(/^[^\n]*<<.*$/m, "")), clean)
  assert.ok(!clean.includes("curl *"), clean)
})

test("реальный curl в команде остаётся под детектором", () => {
  const cmd = "echo x && curl -s https://example.com > /tmp/opencode/a"
  assert.ok(NET.test(stripHeredocs(cmd)))
})

test("curl после тела heredoc — ловится", () => {
  const cmd = `cat > /tmp/opencode/a.md <<'EOF'
"curl *": deny
EOF
curl -s https://example.com`
  assert.ok(NET.test(stripHeredocs(cmd)))
})

test("два heredoc подряд", () => {
  const cmd = `cat > a <<EOF
wget example
EOF
cat > b <<'EOF'
ssh host
EOF
echo ok`
  const clean = stripHeredocs(cmd)
  assert.ok(!clean.includes("wget example") && !clean.includes("ssh host"))
})

test("без heredoc строка не меняется", () => {
  const cmd = 'echo "curl *": deny'
  assert.strictEqual(stripHeredocs(cmd), cmd)
})

test("здесь-строка <<< не режется (аргумент команды)", () => {
  const cmd = 'xargs <<< "curl"'
  assert.ok(NET.test(stripHeredocs(cmd)))
})

test("<<- с табами и закрывающим делимитером", () => {
  const cmd = "cat > f <<-EOF\n\tcurl *: deny\n\tEOF\necho ok"
  const clean = stripHeredocs(cmd)
  assert.ok(!clean.includes("curl *"))
})