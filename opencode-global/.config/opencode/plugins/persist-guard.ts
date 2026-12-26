// ~/.config/opencode/plugins/persist-guard.ts
// Гейт Р-105 механически, для всех агентов: на session.idle проверяет свежесть
// persist (--sid) и, если ход прошёл без записи на диск, сам пишет автоснимок
// (kind=note, metadata-only) + шлёт dunst-уведомление + строку в журнал.
// Модель не вызывается, контент не пишется — только факт и метаданные.
//
// Паттерн — session-flush.ts / bugfix-capture.ts (V2: ctx.event.subscribe).
// Прибор: ~/dotfiles/tools/ship-mail/persist.py (check rc 0 = свеже, rc 2 = stale).
// Порог — STALE_MIN=15 внутри persist.py; плагин своих порогов не заводит.

import { Plugin } from "@opencode/plugin"
import { execFile } from "child_process"
import { promisify } from "util"
import { appendFile, mkdir } from "fs/promises"
import { homedir } from "os"
import { join } from "path"

const PERSIST = join(homedir(), "dotfiles", "tools", "ship-mail", "persist.py")
const JOURNAL_DIR = join(homedir(), ".local", "state", "opencode", "persist-guard")

const execFileP = promisify(execFile)

const asRecord = (v: unknown): Record<string, any> =>
  v && typeof v === "object" ? (v as Record<string, any>) : {}

export default Plugin.define({
  id: "persist-guard",
  async setup(ctx: any) {
    // Сессии, у которых между двумя idle была работа (tool/filesystem) —
    // только им автозапись; болтающие без действий получают notify-only.
    const active = new Set<string>()
    const inflight = new Set<string>()

    const journal = async (row: Record<string, unknown>) => {
      try {
        await mkdir(JOURNAL_DIR, { recursive: true })
        await appendFile(join(JOURNAL_DIR, "journal.jsonl"),
          JSON.stringify({ ts: new Date().toISOString(), ...row }) + "\n",
          "utf-8")
      } catch (err) {
        console.error(`[persist-guard] journal failed: ${err}`)
      }
    }

    const notify = async (msg: string) => {
      try {
        await execFileP("notify-send", ["persist-guard", msg], { timeout: 10_000 })
      } catch {
        console.error("[persist-guard] notify-send failed")
      }
    }

    const guard = async (sid: string) => {
      if (!sid || inflight.has(sid)) return
      inflight.add(sid)
      try {
        let rc = 0
        let out = ""
        try {
          const r = await execFileP("python3", [PERSIST, "check", "--sid", sid],
            { timeout: 20_000 })
          rc = r.exitCode ?? 0
          out = (r.stdout || "").trim()
        } catch (e: any) {
          rc = typeof e.code === "number" ? e.code : 1
          out = String(e.stdout || e.message || "").trim()
        }
        if (rc === 0) return // свеже — молчим
        const hadWork = active.has(sid)
        const ts = new Date().toISOString()
        if (hadWork) {
          // Автоснимок: metadata-only, без контента. Сама запись делает
          // persist свежим — повторов на каждом idle нет (самоограничение).
          const text =
            "AUTO persist-guard: ход завершился без записи на диск " +
            `(${out || "persist stale"}). Автозапись метаданных, контент не пишется. ` +
            "Восстановление: persist.py bootstrap --sid " + sid
          try {
            await execFileP("python3",
              [PERSIST, "write", "--sid", sid, "--kind", "note", "--ref",
               "persist-guard-auto", "--text", text], { timeout: 20_000 })
            await journal({ action: "auto-note", sid, detail: out })
            await notify(`сессия ${sid.slice(-8)}: ход без записи — автоснимок сделан`)
          } catch (err) {
            console.error(`[persist-guard] auto-note failed: ${err}`)
            await journal({ action: "auto-note-failed", sid, detail: String(err) })
          }
        } else {
          await journal({ action: "notify-only", sid, detail: out })
          await notify(`сессия ${sid.slice(-8)}: persist устарел, работы не было — запись не создана`)
        }
      } finally {
        inflight.delete(sid)
      }
    }

    await ctx.tool.hook("execute.after", (event: unknown) => {
      const ev = asRecord(event)
      if (typeof ev.sessionID === "string" && ev.sessionID) active.add(ev.sessionID)
    })

    const controller = new AbortController()
    void (async () => {
      for await (const raw of ctx.event.subscribe({ signal: controller.signal })) {
        try {
          const ev = asRecord(raw)
          if (ev.type !== "session.idle") continue
          const payload = asRecord(ev.data ?? ev.properties ?? ev)
          const sid = String(payload.sessionID ?? ev.sessionID ?? "")
          if (!sid) continue
          await guard(sid)
        } catch (err) {
          console.error(`[persist-guard] event handling failed: ${err}`)
        }
      }
    })()

    return () => controller.abort()
  },
})