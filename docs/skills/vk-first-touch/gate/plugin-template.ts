// plugin-template.ts — шаблон плагина OpenCode V2 для гейта первого касания VK.
//
// Назначение: перехватывать команды отправки сообщений ВК в рантайме отдела
// (recruiting-hr-b2b) и требовать вердикт гейта vk_send_gate.py перед отправкой.
// Интеграцию выполняет Отдел Разработки HR (копирует в .opencode/plugins/
// проекта и правит пути под себя); кафедра поставляет шаблон и самотесты.
//
// Формат: V2 (OpenCode 2.0.18), как tree-hygiene.ts (Plugin.define + ctx.tool.hook).
// Политика при сбое гейта: FAIL-CLOSED (отправка блокируется) — исходящее
// внешнее касание не может состояться без вердикта; в отличие от tree-hygiene
// (fail-open), здесь цена ошибки — несанкционированная отправка.
//
// Переменные окружения проекта:
//   VFT_ARTIFACTS — каталог артефактов черновика (card/facts/draft/checklist);
//   VFT_SENT_LOG  — CSV отправленного лога (необязательно);
//   VFT_GATE      — путь к vk_send_gate.py (по умолчанию: рядом с плагином).
//
// Секреты не читаются и не логируются; в вердикт попадают только причины.

import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { join } from "node:path"

// Команды отправки ВК: прямой флаг --send у vk_session/ab_outreach,
// либо вызов messages.send (через любой обёртка-скрипт).
const VK_SEND_RE = /vk_session\.py[^\n]*--send|ab_outreach\.py[^\n]*--send|messages\.send/

function gateCommand(): Promise<{ rc: number; out: string }> {
  return new Promise((resolve) => {
    const gate = process.env.VFT_GATE ?? join(__dirname, "vk_send_gate.py")
    const args = [gate, "--artifacts", process.env.VFT_ARTIFACTS ?? "."]
    const sentLog = process.env.VFT_SENT_LOG
    if (sentLog) args.push("--sent-log", sentLog)
    execFile("python3", args, (err, stdout, stderr) => {
      if (err && !stdout) {
        resolve({ rc: 1, out: `gate error: ${String(stderr || err.message)}` })
        return
      }
      resolve({ rc: err ? (err as unknown as { code?: number }).code ?? 1 : 0, out: String(stdout) })
    })
  })
}

export default Plugin.define({
  id: "vk-first-touch-gate",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async (event: { tool?: string; input?: unknown }) => {
      const tool = String(event?.tool ?? "").toLowerCase()
      // V2: инструмент "shell"; "bash" — для совместимости.
      if (tool !== "bash" && tool !== "shell") return

      const cmd = String((event.input as Record<string, unknown>)?.command ?? "")
      if (!VK_SEND_RE.test(cmd)) return

      // Команда отправки ВК: требуется вердикт гейта (fail-closed).
      const { rc, out } = await gateCommand()
      if (rc !== 0) {
        throw new Error(
          "VK-first-touch-gate: отправка заблокирована — " +
            out.trim().split("\n").slice(0, 4).join("; ") +
            ". Пройди чек-лист b2b-outreach-check и получи мандат; либо покажи " +
            "Смотрителю HR причину остановки.",
        )
      }
      // ALLOW: вердикт получен, отправка разрешена (мандат учтён гейтом).
    })
  },
})
