// ~/.config/opencode/plugins/leak-guard.ts
// Secret guard — redact known local secrets from tool outputs / context
// messages before they reach the model. V2-native Plugin.define, pattern
// follows input-security.ts (same context hook, same content walker).
//
// Secret collection (cache with mtime/size invalidation):
//   createSecretsCollector() reads OpenCode storages via helpers
//     ~/.config/opencode/service.json    — поле "password"
//     ~/.local/share/opencode/auth.json  — все строковые значения
//     ~/.local/state/opencode/service.json — поле "password"
//   and filters by SECRET_GUARD_MIN_LENGTH (default 12).
//
// Cache policy:
//   - Snapshot of mtime+size for each source file.
//   - Re-read at most once per 5 seconds (debounce).
//   - If any source file's mtime or size changed since last read,
//     the secret set is rebuilt. This covers password rotation via
//     `opencode service set password ...` without a backend restart.
//   - Read errors are swallowed (fail-safe): the previous cache is
//     retained, no turn is killed.
//
// Hook:
//   ctx.session.hook("context", ...) — тот же паттерн, что input-security:
//   обходим messages[].content[], redact-им text и tool-result строковые
//   значения. ctx.tool.transform здесь не применим: он регистрирует новые
//   инструменты, а не трансформирует вывод существующих.
//
// Приватность: collected secrets НЕ логируются и не печатаются — ни в
// setup, ни в hook, ни в ошибках. В diagnostic — только длина/количество.
//
// Fail-safe: ошибки setup/hook ловятся и логируются (без самих секретов),
// turn не роняется. Отсутствие стораджей → [] → no-op.

import { Plugin } from "@opencode/plugin"
import {
  appendUnlistedJournal,
  createSecretsCollector,
  detectUnlistedSecrets,
  redactExact,
} from "../lib/leak-guard-helpers.js"
import { homedir } from "node:os"
import { join } from "node:path"

// Журнал НЕучтённых секретов: значение не пишется — только префикс, sha256[:8]
// и длина, чтобы набор можно было пополнить (требование владельца 11.12).
const UNLISTED_JOURNAL = join(homedir(), ".local/state/opencode/leak-guard/unlisted.jsonl")

type JournalEntry = { prefix: string; sha8: string; length: number; kind: string }

const seenUnlisted = new Set<string>()

// Обработать строку: вырезать известные секреты и, если встретился ключ,
// которого нет в наборе, — записать в журнал (без значения).
const scrub = (text: string, secrets: string[], unlisted: JournalEntry[]): string => {
  const redacted = redactExact(text, secrets)
  for (const entry of detectUnlistedSecrets(text, secrets)) {
    if (seenUnlisted.has(entry.sha8)) continue
    seenUnlisted.add(entry.sha8)
    unlisted.push(entry)
  }
  return redacted
}

const redactContent = (
  content: any[] | undefined,
  secrets: string[],
  unlisted: JournalEntry[],
): void => {
  if (!Array.isArray(content)) return
  for (const part of content) {
    if (!part) continue
    if (part.type === "text" && typeof part.text === "string") {
      part.text = scrub(part.text, secrets, unlisted)
    } else if (part.type === "tool-result" && part.result) {
      const res = part.result
      if ((res.type === "text" || res.type === "error") && typeof res.value === "string") {
        res.value = scrub(res.value, secrets, unlisted)
      } else if (res.type === "content" && Array.isArray(res.value)) {
        redactContent(res.value, secrets, unlisted)
      } else if (res.type === "json" && typeof res.value === "string") {
        res.value = scrub(res.value, secrets, unlisted)
      }
    }
  }
}

export default Plugin.define({
  id: "leak-guard",
  async setup(ctx) {
    // Cache with mtime/size invalidation; rebuilds when source files
    // change (e.g. after password rotation) no more often than once
    // per 5 seconds. Errors stay inside the collector (fail-safe).
    const collector = createSecretsCollector()

    try {
      // V2 context hook — messages, уходящие модели (включая tool-result).
      // Паттерн идентичен input-security.ts.
      await ctx.session.hook("context", (event: { messages?: Array<{ content?: any[] }> }) => {
        try {
          const known = collector.getSecrets()
          const unlisted: JournalEntry[] = []
          if (known.length > 0) {
            for (const entry of event?.messages ?? []) {
              redactContent(entry?.content, known, unlisted)
            }
          } else {
            // Набора нет — всё равно ищем явные ключи, чтобы пополнить набор.
            for (const entry of event?.messages ?? []) {
              redactContent(entry?.content, [], unlisted)
            }
          }
          if (unlisted.length > 0) appendUnlistedJournal(UNLISTED_JOURNAL, unlisted)
        } catch (err) {
          // Fail-safe: не роняем turn. Не логируем сами секреты.
          console.error(
            `[leak-guard] redact failed: ${err instanceof Error ? err.message : String(err)}`,
          )
        }
      })
    } catch (err) {
      // Fail-safe: плагин не роняет сессию.
      console.error(
        `[leak-guard] setup failed: ${err instanceof Error ? err.message : String(err)}`,
      )
    }
  },
})
