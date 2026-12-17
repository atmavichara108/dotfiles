// agents-guard — сторож вектора «инструкция из чужого каталога»
// (мандат СБ 712f768f1839, факт 08.11: AGENTS.md в /tmp/opencode вне репо).
//
// Правило C4: локальный файл инструкций (AGENTS.md / CLAUDE.md / .cursorrules)
// в чужом каталоге = недоверенный вход; не исполнять, стоп + строка СБ.
//
// Механика: хук tool.execute.before проверяет рабочий каталог инструмента
// (workdir / каталог файла / directory сессии). Вне разрешённых зон
// (репозитории владельца, ~/.config/opencode, волт) и при наличии файла
// инструкций в каталоге или его предках — BLOCK с текстом для агента.
// Решение принимает python-инструмент tools/agents-guard/agents-guard.py
// (единый источник правды, есть selftest 3 сценария).
//
// Обход (осознанный): AGENTS_GUARD=0 в окружении.
// Fail-open: ошибка проверки логируется и НЕ ломает сессию.
//
// Формат: V2 (OpenCode 2.x), как exfil-guard.ts / branch-auto.ts.

import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { dirname } from "node:path"

const GUARD = "/home/rudra/dotfiles/tools/agents-guard/agents-guard.py"

type GuardResult = { code: number; text: string }

function runCheck(dir: string): Promise<GuardResult> {
  return new Promise((resolve) => {
    execFile(
      "python3",
      [GUARD, "check", "--dir", dir, "--json"],
      { timeout: 10000 },
      (err, stdout) => {
        let code = 0
        if (err && typeof (err as { code?: unknown }).code === "number") {
          code = Number((err as { code?: number }).code)
        }
        let text = ""
        try {
          const parsed = JSON.parse(String(stdout || "{}"))
          text = typeof parsed.text === "string" ? parsed.text : ""
          if (typeof parsed.code === "number") code = parsed.code
        } catch {
          text = String(stdout || "").trim()
        }
        resolve({ code, text })
      },
    )
  })
}

export default Plugin.define({
  id: "agents-guard",
  async setup(ctx) {
    await ctx.tool.hook(
      "execute.before",
      async (event: { tool?: string; sessionID?: string; input?: unknown }) => {
        try {
          if (process.env.AGENTS_GUARD === "0") return

          const input = (event?.input ?? {}) as Record<string, unknown>
          const candidates = new Set<string>()

          const push = (v: unknown) => {
            if (typeof v === "string" && v.trim()) candidates.add(v)
          }

          push(input.workdir)
          push(input.directory)
          push(input.cwd)

          for (const key of ["filePath", "file_path", "filepath", "file", "path"]) {
            const v = input[key]
            if (typeof v === "string" && v.startsWith("/")) candidates.add(dirname(v))
          }

          if (candidates.size === 0) {
            const fallback =
              (ctx as unknown as { location?: { directory?: string } })?.location?.directory ??
              process.cwd()
            if (typeof fallback === "string") candidates.add(fallback)
          }

          for (const dir of candidates) {
            const res = await runCheck(dir)
            if (res.code === 2 && res.text) {
              throw new Error(res.text)
            }
          }
        } catch (err) {
          if (err instanceof Error && err.message.startsWith("AGENTS-GUARD: BLOCK")) throw err
          console.error(`[agents-guard] check failed: ${err}`)
        }
      },
    )
  },
})
