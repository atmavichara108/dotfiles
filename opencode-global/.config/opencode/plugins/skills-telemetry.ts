// skills-telemetry.ts — видимость скиллов в момент запроса (вариант А,
// заказ Spellmaster 09.12). Не решает, «прочитала ли модель»: пишет только
// «какие скиллы были предложены сессии» — имя + sha12.
//
// Метрики не смешиваются:
//   виден   = этот плагин (предложено агенту);
//   вызван  = инструмент `skill` (явный вызов, есть в журнале OpenCode);
//   применён = маркер в тексте скилла (пилот Б, отдельно).
//
// Плагин ничего не меняет в поведении: только читает каталоги скиллов и
// дописывает строку в телеметрию. Ошибки — молча в console.error, сессия
// не падает.
import { Plugin } from "@opencode/plugin"
import { appendFileSync, mkdirSync, readFileSync, readdirSync, statSync } from "node:fs"
import { createHash } from "node:crypto"
import { join } from "node:path"

const HOME = process.env.HOME ?? ""
const STATE = join(HOME, ".local", "state", "opencode", "telemetry", "skills-visible.jsonl")
const GLOBAL_SKILLS = join(HOME, ".config", "opencode", "skills")
const promptCounts = new Map<string, number>()

type SkillRow = { name: string, sha12: string, layer: string }

function sha12(text: string): string {
  return createHash("sha256").update(text).digest("hex").slice(0, 12)
}

function scanDir(root: string, layer: string): SkillRow[] {
  const out: SkillRow[] = []
  try {
    for (const entry of readdirSync(root, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue
      const file = join(root, entry.name, "SKILL.md")
      try {
        const text = readFileSync(file, "utf-8")
        const name = /^name:\s*(.+)$/m.exec(text)?.[1]?.trim() ?? entry.name
        out.push({ name, sha12: sha12(text), layer })
      } catch { /* нет SKILL.md — не скилл */ }
    }
  } catch { /* каталога нет */ }
  return out
}

function visibleSkills(cwd: string): SkillRow[] {
  const rows = [...scanDir(GLOBAL_SKILLS, "global")]
  if (cwd) {
    rows.push(...scanDir(join(cwd, ".opencode", "skills"), "project"))
  }
  // дедуп по имени: приоритет у проектного (он перекрывает общий)
  const byName = new Map<string, SkillRow>()
  for (const r of rows) byName.set(r.name, r)
  return [...byName.values()].sort((a, b) => a.name.localeCompare(b.name))
}

export default Plugin.define({
  id: "skills-telemetry",
  async setup(ctx: any) {
    await ctx.session.hook("prompt", async (event: any) => {
      try {
        const ev = event ?? {}
        const sessionID = String(ev.sessionID ?? "")
        if (!sessionID) return
        // Каталог СЕССИИ, не процесса сервера: иначе проектные скиллы не видны
        // (дефект 09.12: process.cwd() = /home/rudra, проектный слой не логировался).
        const cwd = String(ev.directory ?? ev.cwd ?? ctx.location?.directory ?? process.cwd())
        const skills = visibleSkills(cwd)
        if (!skills.length) return
        // Счётчик запросов в этой сессии (в памяти процесса): позволяет считать
        // «предложений на сессию», а не «записей журнала» (заявка Spellmaster).
        const n = (promptCounts.get(sessionID) ?? 0) + 1
        promptCounts.set(sessionID, n)
        // Начало сессии, если приложение его отдаёт; иначе null.
        let started: number | null = null
        try {
          const s0 = await ctx.session.get({ sessionID })
          const t = s0?.time?.created ?? s0?.created
          if (typeof t === "number") started = t
        } catch {}
        // Бенч-сессии (ROTATOR_DISABLED=1, песочница /tmp) — не «живое
        // использование»: помечаем, чтобы сводка их не смешивала с ним.
        const bench = process.env.ROTATOR_DISABLED === "1"
          || cwd.startsWith("/tmp/")
        // Слои, откуда пришли скиллы: «7 из 25» становится объяснимым без
        // ручного разбора (смещение среды — заявка Spellmaster).
        const layers = [...new Set(skills.map((x: any) => x.layer))].sort()
        const row = {
          ts: Math.floor(Date.now() / 1000),
          session_id: sessionID,
          session_started: started,
          prompt_n: n,
          cwd,
          layers,
          context: bench ? "bench" : "live",
          skills,
        }
        mkdirSync(join(HOME, ".local", "state", "opencode", "telemetry"),
          { recursive: true })
        appendFileSync(STATE, JSON.stringify({ ...row, redacted: true,
          source: "skills-telemetry" }) + "\n")
      } catch (e) {
        try { console.error("[skills-telemetry]", String(e)) } catch {}
      }
    })
  },
})
