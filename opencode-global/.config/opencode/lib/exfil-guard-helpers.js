// exfil-guard-helpers.js
// Разбор команды для гейта исходящих данных: «что исполняется» vs «что лежит
// в тексте». Дефект 12.12: правка гейтов через heredoc блокировалась, если в
// ТЕКСТЕ замены встречалось имя сетевой утилиты; письмо с примером пайпа тоже
// не отправлялось. Класс — «строка упоминает, значит делает».
//
// Правила:
//   1. Тело heredoc — ДАННЫЕ и вырезается, КРОМЕ случая, когда heredoc
//      скармливается интерпретатору (python/node/perl/ruby/php/lua) — там это
//      КОД, его надо смотреть.
//   2. Аргументы echo/printf — данные: кавычки в этих строках вырезаются.
//   3. Всё остальное считается исполняемым.

import { homedir } from "node:os"

const INTERPRETERS = new Set(["python", "python3", "node", "perl", "ruby", "php", "lua"])

function isInterpreterTok(tok) {
  const base = String(tok || "").split("/").pop() || ""
  return INTERPRETERS.has(base)
}

// Вырезать тела heredoc, оставив тела, скармливаемые интерпретатору.
export function stripHeredocs(cmd) {
  if (typeof cmd !== "string" || !cmd.includes("<<")) return cmd
  const lines = cmd.split("\n")
  const out = []
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const m = /<<-?\s*(['"]?)([A-Za-z_][A-Za-z0-9_]*)\1/.exec(line)
    if (!m) {
      out.push(line)
      continue
    }
    const marker = m[2]
    // кому скармливается: первый токен строки (после ;/&&/|) и «-c»
    const head = line.slice(0, m.index)
    const firstTok = (head.split(/[;|&]/).pop() || "").trim().split(/\s+/)[0] || ""
    const interp = isInterpreterTok(firstTok)
    out.push(line)
    i++
    const body = []
    while (i < lines.length && lines[i].trim() !== marker) {
      body.push(lines[i])
      i++
    }
    if (interp) out.push(...body) // код интерпретатора — смотрим
    else out.push(" ") // данные — не смотрим
  }
  return out.join("\n")
}

// Данные в аргументах echo/printf (кавычки) не исполняются.
export function maskEchoData(cmd) {
  if (typeof cmd !== "string") return cmd
  return cmd
    .split("\n")
    .map((line) => {
      const t = line.trim()
      if (!/^(echo|printf)\b/.test(t)) return line
      return t.replace(/'(?:[^'\\]|\\.)*'/g, "''").replace(/"(?:[^"\\]|\\.)*"/g, '""')
    })
    .join("\n")
}

// Итоговый «исполняемый текст» команды для проверки сетевых вызовов.
export function executableText(cmd) {
  return maskEchoData(stripHeredocs(cmd))
}

export default Object.assign(async () => ({}), {
  stripHeredocs,
  maskEchoData,
  executableText,
})
