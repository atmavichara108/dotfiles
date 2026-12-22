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
//
// Слоты разрешённых источников (13.12, решение ЦУ, D-113): решение «пускать
// ли Named-источник» живет здесь, а не в плагине — его можно проверить
// офлайн (exfil-guard-helpers.test.mjs). Гейт не ослабляется: слот — это
// ИМЕНА хостов из allow-hosts.json, у каждого причина, цель и срок.
// Отсутствие распознанного адреса = отказ (fail-closed): «не распознал» не
// значит «можно».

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

// ---- Слоты: имена хостов в исполняемом тексте --------------------------------

// хост после схемы (https://github.com/… → github.com; userinfo@ отрезается
// в normalizeHost, поэтому «//user@host» не даст ложного «user»).
const SCHEME_HOST = /(?:https?|ftp|sftp|ssh|git|rsync):\/\/([^\/\s'"]+)/gi
// форма scp/ssh: user@host[:port]
const USERHOST = /(?:^|[\s'"(=])[A-Za-z0-9._-]+@([A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)/g

function normalizeHost(raw) {
  let h = String(raw || "").trim().toLowerCase()
  const at = h.lastIndexOf("@")
  if (at >= 0) h = h.slice(at + 1) // userinfo — не хост
  h = h.replace(/^\[|\]$/g, "") // [v6]
  h = h.replace(/:\d+$/, "") // порт
  return h.replace(/\.$/, "") // хвостовая точка FQDN
}

function isLocalHost(h) {
  if (!h) return true
  if (h === "localhost" || h === "::1" || h === "0.0.0.0") return true
  if (/^127(?:\.\d{1,3}){3}$/.test(h)) return true // loopback
  if (/^10(?:\.\d{1,3}){3}$/.test(h)) return true
  if (/^192\.168(?:\.\d{1,3}){2}$/.test(h)) return true
  if (/^172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}$/.test(h)) return true
  if (/^169\.254(?:\.\d{1,3}){2}$/.test(h)) return true
  // 100.64.0.0/10 — CGNAT, там живут tailnet-адреса (100.x) — свои
  if (/^100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2}$/.test(h)) return true
  if (/^f[cd][0-9a-f]{2}:/i.test(h)) return true // ULA fc00::/7
  if (/^fe80:/i.test(h)) return true // link-local
  return false
}

// Распознанные ВНЕШние хосты исполняемого текста (локальные не считаются:
// к ним гейт относится как раньше — отказ, если нет слота).
export function networkHosts(code) {
  const text = String(code || "")
  const out = new Set()
  const push = (raw) => {
    const h = normalizeHost(raw)
    if (h && !isLocalHost(h)) out.add(h)
  }
  for (const m of text.matchAll(SCHEME_HOST)) push(m[1])
  for (const m of text.matchAll(USERHOST)) push(m[1])
  return [...out]
}

// Решение по слоту: allow=true ТОЛЬКО когда найден хоть один хост и все
// найденные — в наборе разрешённых. Ноль хостов = отказ (fail-closed).
export function decideNetwork(code, allowedHosts) {
  const hosts = networkHosts(code)
  const allow = hosts.length > 0 && hosts.every((h) => allowedHosts.has(h))
  return { allow, hosts }
}

// Живые слоты: запись без срока или с истёкшим сроком не живёт (условие ЦУ
// 13.12 — исключение адресное, с причиной и сроком; молчаливого «навсегда»
// нет). today — ISO-дата YYYY-MM-DD (инъекция для тестов).
export function liveAllowedHosts(slots, today = new Date().toISOString().slice(0, 10)) {
  const set = new Set()
  for (const s of slots || []) {
    if (!s || !s.host) continue
    const exp = String(s.expires || "")
    if (!exp || exp < today) continue
    set.add(normalizeHost(s.host))
  }
  return set
}

export default Object.assign(async () => ({}), {
  stripHeredocs,
  maskEchoData,
  executableText,
  networkHosts,
  decideNetwork,
  liveAllowedHosts,
})