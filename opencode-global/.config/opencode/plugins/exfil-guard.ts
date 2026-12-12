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
import { executableText } from "../lib/exfil-guard-helpers.js"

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
        // Если команда начинается с известной сетевой утилиты, её шильдит
        // permission-контур (`curl*`, `wget*`, `ssh*`, ...). Гейт ловит
        // только вложенные/замаскированные случаи.
        if (NET_PREFIX_RE.test(cmd.trim())) return
        // Смотрим ИСПОЛНЯЕМЫЙ текст: тела heredoc-данных и аргументы echo/printf
        // не считаются вызовом (дефект 12.12: правка гейтов через heredoc и письмо
        // с примером пайпа блокировались). Heredoc интерпретатору остаётся кодом.
        const code = executableText(cmd)
        if (NET_RE.test(code)) {
          const goal = process.env.SESSION_GOAL ?? "цель не зафиксирована"
          const desc = await describeCmd(code, goal)
          throw new Error(
            "ExfilGuard: исходящая сетевая команда обнаружена не напрямую. " +
            "Разрешаю только через permission-контур (curl*/wget*/ssh*/scp*/rsync*) " +
            "или осознанно EXFIL_OK=1.\n" +
            "--- автописание гейта (что/куда/риск) ---\n" + desc,
          )
        }
      } catch (err) {
        if (err instanceof Error && err.message.startsWith("ExfilGuard:")) throw err
        console.error(`[exfil-guard] check failed: ${err}`)
      }
    })
  },
})
