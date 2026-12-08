// ~/.config/opencode/plugins/rotator-router.ts
// Ротатор v2 — маршрутизация модели по таблице (спека части B:
// dotfiles/docs/specs/rotator-v2-plugin-and-pins.md; контракт —
// волт docs/specs/rotator-v2-routing-core.md §6–7).
//
// Источники (только чтение): pool.json (жёсткий фильтр enabled), admission.json
// (только admitted), routing.yaml (класс/роль → кандидаты, порядок = failover).
// Секретов не читаем; журнал — только мета (redacted:true).
//
// Принцип: плагин применяет решение таблицы, не изобретает его. Любая ошибка
// чтения/разбора → деградация: агент остаётся на своём пине, пользователь не
// видит ошибок (одна строка в console.error/журнал).
import { Plugin } from "@opencode/plugin"
import { appendFileSync, existsSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs"
import { join } from "node:path"

const VAULT = process.env.ROTATOR_VAULT ?? `${process.env.HOME}/Projects/OpenCode-Vault`
const ROUTING_DIR = join(VAULT, "control-plane", "routing")
const JOURNAL = join(VAULT, "control-plane", "telemetry", "switch-journal.jsonl")
const CLASSIFIER_TIMEOUT_MS = 8000
const DEGRADE_TTL_MS = 5 * 60 * 1000
// Бенч/явная модель: ROTATOR_DISABLED=1 — плагин не вмешивается (иначе он
// переключает модель сессии и измерение «эта модель» теряет смысл).
const DISABLED = process.env.ROTATOR_DISABLED === "1"
// Персист sticky/failover (ЦУ: не переживает рестарт без файла). Единственный
// писатель — плагин; файл битый/нет — деградация к выбору по таблице.
const STATE_FILE = join(VAULT, "control-plane", "telemetry", "rotator-state.json")
const STATE_KEEP = 200

type ModelRef = { providerID: string, id: string }
type Candidate = { provider: string, model: string, priority: number }
type Routing = {
  defaultRole: string
  agentRoles: Record<string, string>
  candidates: Record<string, Candidate[]>
  classifier: ModelRef | null
  classifierRoles: string[]
}

function log(...args: unknown[]) {
  try { console.error("[rotator-router]", ...args) } catch {}
}

function readJson(path: string): any | null {
  try { return JSON.parse(readFileSync(path, "utf-8")) } catch { return null }
}

// Мини-парсер routing.yaml под наш формат (без внешних зависимостей).
function parseRouting(text: string): Routing {
  const out: Routing = {
    defaultRole: "general",
    agentRoles: {},
    candidates: {},
    classifier: null,
    classifierRoles: [],
  }
  const lines = text.split("\n")
  let section = ""
  let currentClass = ""
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, "")
    if (!line.trim() || line.trim().startsWith("#")) continue
    if (/^default:/.test(line)) { section = "default"; continue }
    if (/^agent_roles:/.test(line)) { section = "agent_roles"; continue }
    if (/^candidates:/.test(line)) { section = "candidates"; continue }
    if (/^classifier:/.test(line)) { section = "classifier"; continue }
    if (/^classes:|^version:|^updated:|^owner_word:/.test(line)) { section = ""; continue }

    if (section === "default") {
      const m = line.match(/^\s+role:\s*(\S+)/)
      if (m) out.defaultRole = m[1]
      continue
    }
    if (section === "agent_roles") {
      const m = line.match(/^\s+([A-Za-z0-9_-]+):\s*([A-Za-z0-9_-]+)\s*$/)
      if (m) out.agentRoles[m[1]] = m[2]
      continue
    }
    if (section === "candidates") {
      const cls = line.match(/^\s{2}([A-Za-z0-9_-]+):\s*$/)
      if (cls) { currentClass = cls[1]; out.candidates[currentClass] ??= []; continue }
      const item = line.match(/^\s*-\s*\{([^}]*)\}/)
      if (item && currentClass) {
        const fields: Record<string, string> = {}
        for (const part of item[1].split(",")) {
          const kv = part.match(/\s*([A-Za-z_]+):\s*([^,]+)/)
          if (kv) fields[kv[1]] = kv[2].trim()
        }
        if (fields.provider && fields.model) {
          out.candidates[currentClass].push({
            provider: fields.provider,
            model: fields.model,
            priority: Number(fields.priority ?? 100),
          })
        }
        continue
      }
      continue
    }
    if (section === "classifier") {
      const m = line.match(/^\s+model:\s*\{\s*provider:\s*([^,]+),\s*model:\s*([^}]+)\}/)
      if (m) out.classifier = { providerID: m[1].trim(), id: m[2].trim() }
      const roles = line.match(/^\s+roles_requiring_classifier:\s*\[([^\]]*)\]/)
      if (roles) out.classifierRoles = roles[1].split(",").map((x: string) => x.trim()).filter(Boolean)
      continue
    }
  }
  for (const k of Object.keys(out.candidates)) {
    out.candidates[k].sort((a, b) => a.priority - b.priority)
  }
  return out
}

function loadRouting(): Routing | null {
  try {
    const text = readFileSync(join(ROUTING_DIR, "routing.yaml"), "utf-8")
    return parseRouting(text)
  } catch (e) {
    log("routing.yaml недоступен — деградация", String(e))
    return null
  }
}

function admission(): Set<string> {
  const out = new Set<string>()
  const d = readJson(join(ROUTING_DIR, "admission.json"))
  for (const m of d?.models ?? []) {
    if (m?.status === "admitted" && m.provider && m.model) {
      out.add(`${m.provider}\u0000${m.model}`)
    }
  }
  return out
}

function poolEnabled(): (provider: string, model: string) => boolean {
  const d = readJson(join(ROUTING_DIR, "pool.json"))
  const providers: any = d?.providers ?? {}
  return (provider: string, model: string) => {
    const p = providers?.[provider]
    if (p?.enabled !== true) return false  // D2: провайдер должен быть включён
    const m = p.models?.[model]
    return m?.enabled === true             // D2: неизвестная модель = выключена
  }
}

// Кэш деградации провайдеров (429/5xx).
const degraded = new Map<string, number>()
function isDegraded(provider: string): boolean {
  const until = degraded.get(provider) ?? 0
  return Date.now() < until
}

function pickCandidates(
  routing: Routing,
  role: string,
  admitted: Set<string>,
  enabled: (p: string, m: string) => boolean,
): Candidate[] {
  const list = routing.candidates[role] ?? routing.candidates[routing.defaultRole] ?? []
  return list.filter((c) =>
    admitted.has(`${c.provider}\u0000${c.model}`) &&
    enabled(c.provider, c.model) &&
    !isDegraded(c.provider),
  )
}

function journal(row: Record<string, unknown>) {
  try {
    appendFileSync(JOURNAL, JSON.stringify({ ...row, redacted: true, source: "rotator-plugin" }) + "\n")
  } catch (e) {
    log("журнал недоступен (решение не потеряно)", String(e))
  }
}

type SessState = { role: string, index: number, ts?: number }

function loadState(): Map<string, SessState> {
  const out = new Map<string, SessState>()
  try {
    const d = JSON.parse(readFileSync(STATE_FILE, "utf-8"))
    for (const [sid, raw] of Object.entries(d ?? {})) {
      const v = asRecord(raw)
      if (typeof v.role === "string" && typeof v.index === "number") {
        out.set(sid, { role: v.role, index: v.index, ts: Number(v.ts ?? 0) })
      }
    }
  } catch { /* нет/битый — начинаем с пустого: выбор по таблице */ }
  return out
}

function saveState(st: Map<string, SessState>) {
  try {
    const entries = [...st.entries()].sort((a, b) => (b[1].ts ?? 0) - (a[1].ts ?? 0)).slice(0, STATE_KEEP)
    const obj: Record<string, SessState> = {}
    for (const [sid, v] of entries) obj[sid] = v
    const tmp = STATE_FILE + ".tmp"
    writeFileSync(tmp, JSON.stringify(obj))
    renameSync(tmp, STATE_FILE)
  } catch (e) { log("state persist: деградация", String(e)) }
}

function asRecord(v: unknown): Record<string, any> {
  return (v && typeof v === "object") ? v as Record<string, any> : {}
}

export default Plugin.define({
  id: "rotator-router",
  async setup(ctx: any) {
    // mtime-кэш таблиц: перечитываем не чаще, чем меняются файлы
    const mtimes = () => {
      const out: number[] = []
      for (const name of ["routing.yaml", "pool.json", "admission.json"]) {
        try { out.push(statSync(join(ROUTING_DIR, name)).mtimeMs) }
        catch { out.push(-1) }
      }
      return out.join(",")
    }
    let cacheSig = ""
    let routing = loadRouting()
    let admitted = admission()
    let enabled = poolEnabled()
    const refresh = () => {
      try {
        const sig = mtimes()
        if (sig !== cacheSig) {  // D1: любой из трёх файлов, не только routing.yaml
          cacheSig = sig
          routing = loadRouting()
          admitted = admission()
          enabled = poolEnabled()
        }
      } catch { /* файл пропал — работаем на прошлых данных */ }
    }
    refresh()

    // sessionID → { role, index } для sticky/failover; персист в STATE_FILE
    const sessionState = loadState()
    const persist = () => {
      const now = Math.floor(Date.now() / 1000)
      for (const v of sessionState.values()) v.ts = now
      saveState(sessionState)
    }

    const sessionRole = async (sessionID: string): Promise<string> => {
      try {
        const s = await ctx.session.get({ sessionID })
        const agent = String(s?.agent ?? "")
        if (routing && agent && routing.agentRoles[agent]) return routing.agentRoles[agent]
      } catch {}
      return routing?.defaultRole ?? "general"
    }

    const classify = async (text: string): Promise<string | null> => {
      if (!routing?.classifier) return null
      try {
        const res = await Promise.race([
          ctx.experimental.generate.text({
            model: routing.classifier,
            prompt:
              "Определи класс задачи одним словом из списка: code, build, reason, " +
              "fast, vision, review, verify, general. Ответ — только слово.\n\n" +
              String(text).slice(0, 2000),
          }),
          new Promise((resolve) => setTimeout(() => resolve(null), CLASSIFIER_TIMEOUT_MS)),
        ])
        const word = String(asRecord(res).text ?? "").trim().toLowerCase()
        const known = new Set(["code", "build", "reason", "fast", "vision", "review", "verify", "general"])
        return known.has(word) ? word : null
      } catch {
        return null // деградация: базовый класс роли
      }
    }

    // prompt: класс → switchModel. Провайдер меняется здесь, до model.resolve.
    await ctx.session.hook("prompt", async (event: any) => {
      if (DISABLED) return
      try {
        refresh()
        if (!routing) return
        const ev = asRecord(event)
        const sessionID = String(ev.sessionID ?? "")
        if (!sessionID) return
        const role = await sessionRole(sessionID)
        let fromProvider: string | null = null
        let fromModel: string | null = null
        try {
          const st0 = await ctx.session.get({ sessionID })
          fromProvider = st0?.model?.providerID ?? null
          fromModel = st0?.model?.id ?? null
        } catch {}
        const mayClassify = routing.classifierRoles.includes(role)
        // D3: verify/review и прочие вне списка — всегда класс роли (Р-109)
        const cls = mayClassify
          ? ((await classify(String(ev.prompt?.text ?? ""))) ?? role)
          : role
        const list = pickCandidates(routing, cls, admitted, enabled)
        const pick = list[0]
        if (!pick) return // нет кандидатов — пины остаются
        sessionState.set(sessionID, { role: cls, index: 0 })
        persist()
        await ctx.session.switchModel({
          sessionID,
          model: { providerID: pick.provider, id: pick.model },
        })
        journal({
          ts: Math.floor(Date.now() / 1000), session_id: sessionID,
          agent: role, class: cls, role, from_provider: fromProvider,
          from_model: fromModel, to_provider: pick.provider,
          to_model: pick.model, reason: "prompt-class",
        })
      } catch (e) {
        log("prompt hook: деградация", String(e))
      }
    })

    // experimental.model.resolve: primary — sticky (не трогаем); compaction/title —
    // дешёвая модель ТОГО ЖЕ провайдера (иначе unavailable).
    await ctx.session.hook("experimental.model.resolve", (event: any) => {
      if (DISABLED) return
      try {
        const ev = asRecord(event)
        if (ev.kind === "primary") return // sticky: selected уже наш выбор
        const model = asRecord(ev.model)
        const providerID = String(model.providerID ?? "")
        if (!providerID) return
        const cheap = (routing?.candidates["fast"] ?? []).find(
          (c) => c.provider === providerID && admitted.has(`${c.provider}\u0000${c.model}`) && enabled(c.provider, c.model),
        )
        if (cheap && cheap.model !== model.id) {
          ev.model = { providerID, id: cheap.model }
          // D5: проба факта — видно в логе сервера, что мутация применилась
          log("model.resolve kind=", ev.kind, "→", providerID, cheap.model)
        }
      } catch (e) {
        log("model.resolve: деградация", String(e))
      }
    })

    // retry: failover на следующего кандидата того же класса.
    await ctx.session.hook("retry", async (event: any) => {
      if (DISABLED) return
      try {
        const ev = asRecord(event)
        const sessionID = String(ev.sessionID ?? "")
        const st = sessionID ? sessionState.get(sessionID) : undefined
        if (!sessionID || !st || !routing) return
        const list = pickCandidates(routing, st.role, admitted, enabled)
        const next = list[st.index + 1]
        if (next) {
          st.index += 1
          sessionState.set(sessionID, st)
          persist()
          await ctx.session.switchModel({
            sessionID,
            model: { providerID: next.provider, id: next.model },
          })
          ev.decision = { retry: true, delay: 0 }
          journal({
            ts: Math.floor(Date.now() / 1000), session_id: sessionID,
            agent: st.role, class: st.role, role: st.role,
            from_provider: null, from_model: null,
            to_provider: next.provider, to_model: next.model,
            reason: "failover",
          })
        }
      } catch (e) {
        log("retry hook: деградация", String(e))
      }
    })

    // http.response: 429/5xx → провайдер деградирован на TTL.
    await ctx.session.hook("http.response", (event: any) => {
      try {
        const ev = asRecord(event)
        const status = Number(ev.response?.status ?? 0)
        if (status === 429 || status >= 500) {
          const provider = String(asRecord(ev.model).providerID ?? "")
          if (provider) degraded.set(provider, Date.now() + DEGRADE_TTL_MS)
        }
      } catch (e) {
        log("http.response: деградация", String(e))
      }
    })
  },
})
