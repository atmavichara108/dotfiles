// ~/.config/opencode/plugins/secrets-guard.ts
// Гейт путей секретов (мандат СБ C1, расширено 2026-12-11 по P0 ЦУ).
//
// Почему не хватило конфига: `external_directory` в opencode.jsonc и в
// frontmatter агента НЕ закрывает `read` — проверено dummy-файлами (без
// реальных секретов). Причины названы:
//   1) внешний файл авторизуется ресурсом КАТАЛОГА (`<dir>/*`), поэтому
//      файловые шаблоны (`*.pem`, `credentials.json`, `.secrets/*`) не
//      совпадают с ресурсом никогда;
//   2) glob не заходит в dot-каталоги по умолчанию, поэтому `**/.secrets/**`
//      тоже не срабатывает.
// Значит гейт должен стоять на уровне инструмента и смотреть сам путь.
//
// Что делает: для ЛЮБОГО инструмента с path-полем (read/grep/glob/list/…)
// и для bash проверяет путь по набору секретных мест. Обычные файлы не
// задеты — правило срабатывает только на секретные пути (требование
// владельца: «защита железная и умная — не мешать работе»).
//
// Легитный доступ владельца — через owner-gate ask_secret (target=~/.secrets).
// Осознанный обход: `SECRETS_OK=1` с причиной.
// Fail-open на ошибках разбора (логируем, turn не роняем).

import { Plugin } from "@opencode/plugin"
import { bashReadsSecret, isSecretPath, pathsFromInput } from "../lib/guard-paths-helpers.js"

const DENY_MESSAGE =
  "SecretsGuard: путь секретов закрыт для модели (~/.secrets, auth.json, opencode.db, " +
  "service.json, tg.env, .env, *.pem, credentials.json). Легитный путь — owner-gate " +
  "ask_secret (target=~/.secrets). Осознанный обход: SECRETS_OK=1 с причиной."

export default Plugin.define({
  id: "secrets-guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async (event: { tool?: string; input?: unknown }) => {
      try {
        if (process.env.SECRETS_OK === "1") return
        const tool = String(event?.tool ?? "").toLowerCase()
        const input = event?.input ?? {}

        // В V2 инструмент называется `shell` (проверено живым событием 11.12:
        // {tool:"shell"}); прежняя проверка `=== "bash"` не срабатывала НИКОГДА.
        // Принимаем оба имени, чтобы не зависеть от версии.
        if (tool === "bash" || tool === "shell") {
          const cmd = String((input as { command?: unknown })?.command ?? "")
          if (cmd && bashReadsSecret(cmd)) throw new Error(DENY_MESSAGE)
          return
        }

        // Прочие инструменты: смотрим path-поля. Если инструмент неизвестен,
        // но принёс путь — правило всё равно применяется.
        for (const p of pathsFromInput(input as Record<string, unknown>)) {
          if (isSecretPath(p)) throw new Error(DENY_MESSAGE)
        }
      } catch (err) {
        if (err instanceof Error && err.message.startsWith("SecretsGuard:")) throw err
        console.error(`[secrets-guard] check failed: ${err}`)
      }
    })
  },
})
