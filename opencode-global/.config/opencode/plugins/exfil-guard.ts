// ~/.config/opencode/plugins/exfil-guard.ts
// Гейт рантайма для исходящих данных (мандат СБ, 2026-11-06).
// Не пускает сетевые исходящие команды в обход permission-списка.
//
// Почему: `bash` с вложенным `curl`/`wget`/`ssh`/`scp`/`rsync` внутри пайпа
// не всегда попадает под prefix-permission `curl*`; без гейта это тихая
// утечка данных за пределы хоста. Гейт fail-open на ошибках, но fail-closed
// на подозрении.
//
// Обход (осознанный): `EXFIL_OK=1` в окружении команды.
// Внешние fetch-инструменты OpenCode (webfetch/websearch) покрываются
// обычным permission-контуром и здесь не дублируются.

import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { appendFile, mkdir } from "node:fs/promises"
import { homedir } from "node:os"
import { join } from "node:path"
import { hasExfilMarker, stripHeredocs } from "../lib/exfil-guard-helpers.js"

// Вердикт СБ 9249ee964528 (cu-sb-exfil-ok-prefix-1229, вариант 1):
// осознанный обход — ТОЛЬКО явный префикс команды, с обязательным журналом;
// не отменяет deny/секреты/fail-closed; не действует для команд из
// недоверенного контента (C4 — контроль верхнего контура: непроверенный
// текст не исполняется; видимость обходов — журнал, полная команда).
const JOURNAL_DIR = join(
  homedir(), ".local", "state", "opencode", "exfil-guard")
import { stripHeredocs } from "../lib/exfil-guard-helpers.js"

// Детерминированное автописание гейта (приложение 1, требования СБ):
// ЧТО/КУДА/РИСК — разбор команды, ЗАЧЕМ — дословно из цели. Секретный путь и
// опасные классы — блок внутри разбора. Слоты ступени 4 идут тем же путём
// (selftest tools/exfil-gate).
const DESCRIBE = "/home/rudra/dotfiles/tools/exfil-gate/describe.py"

function describeCmd(cmd: string, goal: string): Promise<string> {
  return new Promise((resolve) => {
    execFile(
      "/usr/bin/env",
      ["python3", DESCRIBE, cmd, "--goal", goal],
      { timeout: 10000 },
      (_err, stdout, stderr) => {
        const out = String(stdout ?? "").trim()
        resolve(out || String(stderr ?? "").trim().slice(0, 400))
      },
    )
  })
}

export default Plugin.define({
  id: "exfil-guard",
  async setup(ctx) {
    const NET_RE = /\b(curl|wget|ssh|scp|rsync|nc|ncat)\b/
    const NET_PREFIX_RE = /^(curl|wget|ssh|scp|rsync|nc|ncat)\b/

    await ctx.tool.hook("execute.before", async (event: { tool?: string; input?: unknown }) => {
      try {
        if (process.env.EXFIL_OK === "1") return
        const tool = String(event?.tool ?? "").toLowerCase()
        // V2 зовёт инструмент "shell" — проверка только на "bash" не срабатывала (11.12).
        if (tool !== "bash" && tool !== "shell") return
        const cmd = String((event?.input as { command?: unknown })?.command ?? "")
        if (!cmd) return
        // Вердикт СБ: маркер — только явный префикс (helper проверяет форму).
        const marked = hasExfilMarker(cmd)
        // Если команда начинается с известной сетевой утилиты, её шильдит
        // permission-контур (`curl*`, `wget*`, `ssh*`, ...). Гейт ловит
        // только вложенные/замаскированные случаи.
        if (NET_PREFIX_RE.test(cmd.trim())) return
        // Данные ≠ вызов: тело heredoc вырезается до матчинга (дефект ЦУ
        // cu-fix-ic-exfil-heredoc-1229 — блок на `"curl *": deny` внутри
        // heredoc с примерами правил). Здесь-строки <<< остаются под
        // детектором: это аргумент команды.
        if (NET_RE.test(stripHeredocs(cmd))) {
          const goal = process.env.SESSION_GOAL ?? "цель не зафиксирована"
          const desc = await describeCmd(cmd, goal)
          const failClosed = desc.startsWith("БЛОК")
          // Условие 3 СБ: маркер отменяет только ask-путь; deny/секреты/
          // неизвестный адрес (fail-closed, префикс «БЛОК») блокируются и с ним.
          if (!marked || failClosed) {
            throw new Error(
              "ExfilGuard: исходящая сетевая команда обнаружена не напрямую. " +
              "Разрешаю только через permission-контур (curl*/wget*/ssh*/scp*/rsync*) " +
              "или осознанно — явный префикс EXFIL_OK=1 (журнал обязателен).\n" +
              "--- автописание гейта (что/куда/риск) ---\n" + desc +
              (marked ? "\nEXFIL_OK не отменяет deny/fail-closed (вердикт СБ 9249ee964528)." : ""),
            )
          }
          // Условие 2 СБ: обход без записи в журнал = дефект.
          try {
            await mkdir(JOURNAL_DIR, { recursive: true })
            await appendFile(
              join(JOURNAL_DIR, "journal.jsonl"),
              JSON.stringify({
                ts: new Date().toISOString(),
                sid: typeof (event as { sessionID?: unknown }).sessionID === "string"
                  ? (event as { sessionID: string }).sessionID : "",
                cwd: ctx.location?.directory ?? "",
                cmd,
                describe_head: desc.split("\n")[0].slice(0, 200),
                result: "allowed-by-marker",
              }) + "\n",
              "utf-8",
            )
          } catch (jerr) {
            console.error(`[exfil-guard] journal failed: ${jerr}`)
          }
        }
      } catch (err) {
        if (err instanceof Error && err.message.startsWith("ExfilGuard:")) throw err
        console.error(`[exfil-guard] check failed: ${err}`)
      }
    })
  },
})
