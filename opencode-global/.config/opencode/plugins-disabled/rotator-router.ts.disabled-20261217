// ~/.config/opencode/plugins/rotator-router.ts
// Ротатор v2 — маршрутизация модели по таблице (спека части B:
// dotfiles/docs/specs/rotator-v2-plugin-and-pins.md; контракт —
// волт docs/specs/rotator-v2-routing-core.md §6–7).
//
// Источники (только чтение): pool.json (жёсткий фильтр enabled), admission.json
// (admitted — все классы; partial — только классы из allowed_roles),
// routing.yaml (класс/роль → кандидаты, порядок = failover).
// Секретов не читаем; журнал — только мета (redacted:true).
//
// Принцип: плагин применяет решение таблицы, не изобретает его. Любая ошибка
// чтения/разбора → деградация: агент остаётся на своём пине, пользователь не
// видит ошибок (одна строка в console.error/журнал).
import { Plugin } from "@opencode/plugin"
import { appendFileSync, existsSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { createHash } from "node:crypto"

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
// Классы задач и классы ролей разделены: классификатор не должен отдавать
// general-промпту review/verify (иначе general уезжал на amd-review и падал
// по дневному лимиту — инцидент 08.12).
const TASK_CLASSES = new Set(["code", "build", "reason", "fast", "vision", "general"])
const ROLE_CLASSES = new Set(["review", "verify"])
// Дневной лимит: модель исключается до времени сброса, а не на 5 минут.
const quarantined = new Map<string, number>()
const DEFAULT_LIMIT_MS = 6 * 60 * 60 * 1000
// Пороги карантина по ТИПУ ошибки (ответ ИПТ 16.12, п.4): лимит квоты и расход —
// не одно и то же, как auth и таймаут. Один TTL на все классы прятал разницу.
const LIMIT_TTL_MS = 60 * 60 * 1000            // rate limit без времени сброса — час
const AUTH_TTL_MS = 12 * 60 * 60 * 1000        // ключ/доступ — полдня, сам не пройдёт
const TIMEOUT_TTL_MS = 15 * 60 * 1000          // таймаут — четверть часа, канал живой
// spend-cap — особый класс (Anthropic enforced_spend_limit_reached): это НЕ rate-limit,
// повторять бессмысленно; считается расходом, алерт + фолбэк (ответ ИПТ, п.5).
function classifyFailure(text: string): "rate_limit" | "auth" | "timeout" | "spend_cap" | "other" {
  const t = String(text)
  if (/enforced_spend_limit_reached|spend.?cap|spending limit|budget.?limit/i.test(t)) return "spend_cap"
  if (/daily usage limit|rate limit|429|too many requests/i.test(t)) return "rate_limit"
  if (/unauthori[sz]ed|invalid api key|forbidden|401|403/i.test(t)) return "auth"
  if (/timeout|timed out|ETIMEDOUT|ECONNRESET|502|503|504/i.test(t)) return "timeout"
  return "other"
}
// Карантин переживает рестарт. Дефект 13.12: карантин жил только в памяти, и после
// каждого перезапуска сессии снова уезжали на канал с исчерпанной суточной квотой
// (amd-radeon: «at most 1 pt per day»), падали и уходили на платный резерв — со
// стороны владельца это выглядело как «ротатор всем ставит платный DeepSeek».
const QUARANTINE_FILE = join(VAULT, "control-plane", "telemetry", "rotator-quarantine.json")

function loadQuarantine() {
  try {
    const d = JSON.parse(readFileSync(QUARANTINE_FILE, "utf-8"))
    const now = Date.now()
    for (const [k, until] of Object.entries(d ?? {})) {
      const t = Number(until)
      if (Number.isFinite(t) && t > now) quarantined.set(k, t)  // просроченные не тащим
    }
  } catch { /* файла нет/битый — начинаем с пустого */ }
}

function saveQuarantine() {
  try {
    const now = Date.now()
    const out: Record<string, number> = {}
    for (const [k, until] of quarantined) if (until > now) out[k] = until
    writeFileSync(QUARANTINE_FILE + ".tmp", JSON.stringify(out))
    renameSync(QUARANTINE_FILE + ".tmp", QUARANTINE_FILE)
  } catch { /* запись не удалась — карантин остаётся в памяти (прежнее поведение) */ }
}

function parseResetMs(text: string): number | null {
  const m = String(text).match(/resets? at ([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9:]{5,8} ?(?:UTC|Z)?)/i)
  if (!m) return null
  const t = Date.parse(m[1].replace(" ", "T").replace(/ ?UTC$/i, "Z"))
  return Number.isFinite(t) ? t : null
}

function isQuarantined(provider: string, model: string): boolean {
  const until = quarantined.get(`${provider}\u0000${model}`) ?? 0
  return Date.now() < until
}

function quarantine(provider: string, model: string, ms: number) {
  quarantined.set(`${provider}\u0000${model}`, Date.now() + ms)
  saveQuarantine()
}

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

// Допуск: admitted — все классы; partial — только те, что в allowed_roles.
// Раньше плагин брал только `admitted`, и четыре честных `partial`-модели
// (step-5-preview, kimi-k3.1-pro, GLM, Hy4) физически не попадали в выбор:
// в каждом классе оставались три кандидата, и хеш-разнообразие крутило слабую
// 35B-A3B по всем сессиям (дефект 10.12, карта глюков п.21).
type AdmissionEntry = { roles: string[] | null, context: number | null, attachments: boolean | null }
type Admission = Map<string, AdmissionEntry>

function admission(): Admission {
  const out: Admission = new Map()
  const d = readJson(join(ROUTING_DIR, "admission.json"))
  for (const m of d?.models ?? []) {
    try {
      if (!m?.provider || !m?.model) continue
      const status = String(m.status ?? "")
      if (status !== "admitted" && status !== "partial") continue
      const roles = Array.isArray(m.allowed_roles)
        ? m.allowed_roles.map((r: unknown) => String(r))
        : null
      // partial без явных ролей не допускаем: неясный допуск = недопуск.
      if (status === "partial" && (!roles || roles.length === 0)) continue
      const ctx = Number(m.context)
      const caps = asRecord(m.capabilities)
      const att = caps.attachments === true ? true : (caps.attachments === false ? false : null)
      out.set(`${m.provider}\u0000${m.model}`, {
        roles,
        context: Number.isFinite(ctx) && ctx > 0 ? ctx : null,
        attachments: att,
      })
    } catch { /* строка битая — пропускаем, остальные работают */ }
  }
  return out
}

function permits(admitted: Admission, provider: string, model: string, cls: string): boolean {
  const entry = admitted.get(`${provider}\u0000${model}`)
  if (!entry) return false
  return !entry.roles || entry.roles.includes(cls)
}

// Контекст модели в токенах: null = не измерен. Неизмеренный контекст нельзя
// считать большим — иначе сессия уезжает на 32k-модель и падает в компакцию.
function contextOf(admitted: Admission, provider: string, model: string): number | null {
  return admitted.get(`${provider}\u0000${model}`)?.context ?? null
}

// Сколько контекста сессия держит сейчас. ВАЖНО: session.tokens — накопительный
// расход за всю сессию (сумма входов по всем запросам: сотни миллионов на
// долгоживущих сессиях), он НЕ равен занятому окну. Реальный размер — tokens
// ПОСЛЕДНЕГО ответа ассистента (вход+выход одного запроса). Цепочка: context()
// читается лениво, только когда session.tokens подозрительно велик.
async function sessionNeed(ctx: any, sessionID: string): Promise<number> {
  try {
    const info = await ctx.session.get({ sessionID })
    const t = asRecord(asRecord(info).tokens)
    const total = (Number(t.input) || 0) + (Number(t.output) || 0)
    if (!(Number.isFinite(total) && total > 0)) return 0
    // Малый накопительный итог — сессия короткая, он и есть занятый контекст.
    if (total < 500_000) return total
    // Длинная сессия: ищем последний ответ ассистента с токенами.
    try {
      const msgs = await ctx.session.context({ sessionID })
      for (let i = (msgs?.length ?? 0) - 1; i >= 0; i--) {
        const m = asRecord(msgs?.[i])
        if (String(m.type) !== "assistant") continue
        const mt = asRecord(m.tokens)
        const last = (Number(mt.input) || 0) + (Number(mt.output) || 0)
        if (Number.isFinite(last) && last > 0) return last
      }
    } catch {}
    // Достать последний запрос не удалось — считаем по максимуму осторожно:
    // известное окно не позволит смене, но пин останется на месте (безопасно).
    return Number.POSITIVE_INFINITY
  } catch {
    return 0
  }
}

// Влезает ли занятое в окно кандидата. Запас 25% — иначе сессия приедет сразу
// в компакцию. Неизвестное окно допустимо только для пустой сессии: доказать,
// что оно не меньше занятого, нечем.
function fitsContext(ctxCand: number | null, need: number): boolean {
  if (ctxCand === null) return need === 0
  return need === 0 || ctxCand >= need * 1.25
}

// Окно сессии только растёт: понижение при живой истории запрещено.
// Дефект 11.12 (карта глюков п.42): плагин на каждом промпте переключал модель
// заново и уводил сессию с 1M на 256K; история не влезала, компакция падала
// («summary reached the output token limit»), сессия тихо умирала — на каждом
// новом письме снова. Теперь смена возможна, только если окно не уменьшилось.
// Допуск 3%: каталоги провайдеров округляют окно по-разному (stepfun 1 024 000
// против deepseek 1 048 576 — разница 2,3% на одном и том же «1M»); без него
// честный переход 1M→1M между провайдерами блокировался бы арифметикой.
function mayShrink(ctxNow: number | null, ctxCand: number | null): boolean {
  if (ctxNow === null || ctxCand === null) return false
  return ctxCand >= ctxNow * 0.97
}

// Capability-aware: может ли модель принять вложение-картинку (16.12).
// true — подтверждено в допуске; false/null — нельзя считать, что может.
function attachmentsOf(admitted: Admission, provider: string, model: string): boolean {
  return admitted.get(`${provider}\u0000${model}`)?.attachments === true
}

// Режим рассуждения (variant) живёт в ModelRef.variant: low/medium/high/max и т.п.
// Дефект 17.12: плагин переключал модель, передавая только provider/model, — variant
// сбрасывался на дефолт, и владельцу приходилось вручную выставлять уровень
// рассуждения в каждой сессии. Лечение: нести variant с прежней модели, но ТОЛЬКО
// если новая модель его поддерживает (иначе клиент может отклонить запрос).
// Словари вариантов неизменны внутри процесса — читаем один раз, лениво.
const variantsCache = new Map<string, string[]>()
function variantsOf(ctx: any, provider: string, model: string): string[] | null {
  const key = `${provider}\u0000${model}`
  const cached = variantsCache.get(key)
  if (cached) return cached
  try {
    const list = ctx?.model?.list?.(provider) ?? []
    const info = Array.isArray(list) ? list.find((m: any) => m?.id === model || m?.modelID === model) : null
    const variants = Array.isArray(info?.variants) ? info.variants.map((v: any) => String(v?.id ?? v)) : null
    if (variants) variantsCache.set(key, variants)
    return variants
  } catch {
    return null
  }
}

function pickVariant(ctx: any, fromProvider: string | null, fromModel: string | null,
                     fromVariant: string | null, toProvider: string, toModel: string): string | undefined {
  if (!fromVariant) return undefined
  // та же модель — variant и так её собственный
  if (fromProvider === toProvider && fromModel === toModel) return fromVariant
  const target = variantsOf(ctx, toProvider, toModel)
  if (target && !target.includes(fromVariant)) return undefined  // новой модели такой режим недоступен
  return fromVariant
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

// FNV-1a 32 бита: дешёвый детерминированный сдвиг внутри списка кандидатов.
// Слово владельца 10.12: «нужно наоборот делать разнообразие моделей для разных
// агентов, учитывая их постоянные специфики» — list[0] давал всем одну модель.
function fnv1a(s: string): number {
  let h = 0x811c9dc5
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 0x01000193) >>> 0
  }
  return h >>> 0
}

// Сдвиг от агента, а не от порядка таблицы: тот же агент и класс — та же модель
// (предсказуемо), разные агенты — разные модели (разнообразие). При одном
// кандидате поведение прежнее: fallback стабилен.
function pickOffset(agentKey: string, cls: string, len: number): number {
  if (len <= 1) return 0
  return fnv1a(`${agentKey} ${cls}`) % len
}

function pickCandidates(
  routing: Routing,
  role: string,
  admitted: Admission,
  enabled: (p: string, m: string) => boolean,
): Candidate[] {
  const list = routing.candidates[role] ?? routing.candidates[routing.defaultRole] ?? []
  return list.filter((c) =>
    permits(admitted, c.provider, c.model, role) &&
    enabled(c.provider, c.model) &&
    !isDegraded(c.provider) &&
    !isQuarantined(c.provider, c.model),
  )
}

function journal(row: Record<string, unknown>) {
  try {
    appendFileSync(JOURNAL, JSON.stringify({ ...row, redacted: true, source: "rotator-plugin" }) + "\n")
  } catch (e) {
    log("журнал недоступен (решение не потеряно)", String(e))
  }
}

type SessState = {
  role: string
  index: number
  ts?: number
  // сессия, в которой было вложение-картинка: дальше только vision-модели (16.12)
  vision?: boolean
  // модель до переключения: на неё откатываемся при лимите/429
  prev?: { providerID: string, id: string }
}

function loadState(): Map<string, SessState> {
  const out = new Map<string, SessState>()
  try {
    const d = JSON.parse(readFileSync(STATE_FILE, "utf-8"))
    for (const [sid, raw] of Object.entries(d ?? {})) {
      const v = asRecord(raw)
      if (typeof v.role === "string" && typeof v.index === "number") {
        const prev = asRecord(v.prev)
        const vis = v.vision === true
        out.set(sid, {
          role: v.role, index: v.index, ts: Number(v.ts ?? 0), vision: vis,
          prev: (typeof prev.providerID === "string" && typeof prev.id === "string")
            ? { providerID: prev.providerID, id: prev.id } : undefined,
        })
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

    // Boot-строка: какой именно код загружен. Дефект 11.12 (карта глюков п.26):
    // файл плагина обновлён в 20:23, сервер стартовал в 20:20 — /reload подхватил
    // старый код, и `partial`-модели ещё день оставались невидимыми, потому что
    // отличить «старый код» от «нет кандидатов» было нельзя ничем, кроме чтения файла.
    try {
      const self = readFileSync(new URL(import.meta.url).pathname)
      journal({
        ts: Math.floor(Date.now() / 1000),
        reason: "plugin_boot",
        plugin_sha: createHash("sha1").update(self).digest("hex").slice(0, 10),
        disabled: DISABLED,
      })
    } catch { /* нет файла — не повод падать */ }

    // sessionID → { role, index } для sticky/failover; персист в STATE_FILE
    const sessionState = loadState()
    // Карантин каналов: поднимаем сохранённый (переживает рестарт, п.43)
    loadQuarantine()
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

    const classify = async (text: string, allowed: string[]): Promise<string | null> => {
      if (!routing?.classifier) return null
      try {
        const res = await Promise.race([
          ctx.experimental.generate.text({
            model: routing.classifier,
            prompt:
              "Определи класс задачи одним словом из списка: " + allowed.join(", ") +
              ". Ответ — только слово.\n\n" +
              String(text).slice(0, 2000),
          }),
          new Promise((resolve) => setTimeout(() => resolve(null), CLASSIFIER_TIMEOUT_MS)),
        ])
        const word = String(asRecord(res).text ?? "").trim().toLowerCase()
        return allowed.includes(word) ? word : null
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
        let fromVariant: string | null = null
        let fromAgent = ""
        try {
          const st0 = await ctx.session.get({ sessionID })
          fromProvider = st0?.model?.providerID ?? null
          fromModel = st0?.model?.id ?? null
          fromVariant = st0?.model?.variant ?? null
          fromAgent = String(st0?.agent ?? "")
        } catch {}
        const isRoleClass = ROLE_CLASSES.has(role)
        const mayClassify = !isRoleClass && routing.classifierRoles.includes(role)
        // Картинка в промпте — класс видения, не классификации (дефект 16.12:
        // ротатор уводил сессию с картинкой на модель без vision, запрос падал:
        // «Model DeepSeek-V4-Flash does not support image input»). Классификатор
        // получает только текст и про картинку ничего не знает.
        const existing0 = sessionState.get(sessionID)
        const promptFiles = Array.isArray((ev.prompt as any)?.files) ? (ev.prompt as any).files : []
        const hasImage = promptFiles.some((f: any) => /^image\//i.test(String(f?.mime ?? "")))
        // Сессия, в которой хоть раз была картинка, остаётся «зрячей»: смена на
        // не-vision модель роняет историю с изображением — такой же случай.
        const prevVision = existing0?.vision === true
        const wantVision = hasImage || prevVision
        // D3: verify/review и прочие вне списка — всегда класс роли (Р-109).
        // Классификатор получает только классы задач: review/verify — роли, не задачи.
        let cls = role
        if (wantVision) cls = "vision"
        else if (mayClassify) {
          const got = await classify(String(ev.prompt?.text ?? ""), [...TASK_CLASSES])
          if (got && TASK_CLASSES.has(got)) cls = got
        }
        let list = pickCandidates(routing, cls, admitted, enabled)
        // capability-check: если в промпте картинка или она есть в истории сессии —
        // только модели с подтверждённым входом вложений (индустриальная классика
        // «auto-router игнорирует vision»: LiteLLM #35223; ответ ИЦ 9ef2d53860f5).
        if (wantVision) {
          const capList = list.filter((c) => attachmentsOf(admitted, c.provider, c.model))
          if (capList.length === 0) {
            // Пустой пул после capability-фильтра — не молчать (образец vLLM SR:
            // minimum_candidates после отсева). Пин НЕ остаётся: сообщение ушло бы
            // на модель, которая не примет картинку. Пишем причину и остаёмся.
            journal({
              ts: Math.floor(Date.now() / 1000), session_id: sessionID,
              agent: role, class: cls, role, from_provider: fromProvider, from_model: fromModel,
              to_provider: null, to_model: null, reason: "skip", guard: "capability_empty",
              need_tokens: needTokens, candidates: list.length, required: "attachments",
            })
            return
          }
          list = capList
        }
        // Разнообразие между агентами (слово владельца 10.12): сдвиг от агента,
        // а не list[0]. Карантин/лимиты уже отфильтрованы pickCandidates —
        // hash не выбирает из карантина.
        const agentKey = String(ev.agentID ?? ev.agent ?? "") || fromAgent || sessionID
        const existing = sessionState.get(sessionID)
        // Занятый контекст сессии и окно текущей модели (п.42).
        let needTokens: number
        try {
          needTokens = await sessionNeed(ctx, sessionID)
        } catch { needTokens = 0 }
        const ctxNow = fromProvider && fromModel ? contextOf(admitted, fromProvider, fromModel) : null
        // Кандидаты, в чьё окно влезает уже занятое. Нет таких — не трогаем пин.
        const fits = list.filter((c) => fitsContext(contextOf(admitted, c.provider, c.model), needTokens))
        if (fits.length === 0) {
          journal({
            ts: Math.floor(Date.now() / 1000), session_id: sessionID,
            agent: role, class: cls, role, from_provider: fromProvider, from_model: fromModel,
            to_provider: null, to_model: null, reason: "skip", guard: "context_fit",
            need_tokens: needTokens, ctx_now: ctxNow, candidates: list.length,
          })
          return // окно не подтверждено — пин остаётся
        }
        const offset = pickOffset(agentKey, cls, fits.length)
        // Сдвиг от агента, но по кругу — первый кандидат, который не уменьшает окно.
        let pick: Candidate | undefined
        let pickedIndex = 0
        for (let i = 0; i < fits.length; i++) {
          const idx = (offset + i) % fits.length
          const c = fits[idx]
          if (!existing || mayShrink(ctxNow, contextOf(admitted, c.provider, c.model))) {
            pick = c; pickedIndex = idx; break
          }
        }
        if (!pick) {
          // Живая сессия на модели с неизвестным/меньшим окном: смена запрещена.
          journal({
            ts: Math.floor(Date.now() / 1000), session_id: sessionID,
            agent: role, class: cls, role, from_provider: fromProvider, from_model: fromModel,
            to_provider: null, to_model: null, reason: "skip", guard: "context_shrink",
            need_tokens: needTokens, ctx_now: ctxNow, candidates: fits.length,
          })
          sessionState.set(sessionID, { role: cls, index: 0, prev: existing?.prev, vision: wantVision })
          persist()
          return
        }
        // Та же модель — переключать нечего (762 из 1015 записей журнала были
        // переключением «в себя»): состояние обновляем, вызов пропускаем.
        if (fromProvider === pick.provider && fromModel === pick.model) {
          sessionState.set(sessionID, { role: cls, index: pickedIndex, prev: existing?.prev, vision: wantVision })
          persist()
          return
        }
        const prevModel = existing?.prev
          ?? (fromProvider && fromModel ? { providerID: fromProvider, id: fromModel } : undefined)
        // sticky: первый выбор — offset (не 0), дальше failover идёт по list[index+1]
        sessionState.set(sessionID, { role: cls, index: pickedIndex, prev: prevModel, vision: wantVision })
        persist()
        const carryVariant = pickVariant(ctx, fromProvider, fromModel, fromVariant, pick.provider, pick.model)
        await ctx.session.switchModel({
          sessionID,
          model: { providerID: pick.provider, id: pick.model, ...(carryVariant ? { variant: carryVariant } : {}) },
        })
        journal({
          ts: Math.floor(Date.now() / 1000), session_id: sessionID,
          agent: role, class: cls, role, from_provider: fromProvider,
          from_model: fromModel, from_variant: fromVariant,
          to_provider: pick.provider,
          to_model: pick.model, to_variant: carryVariant ?? null, reason: "prompt-class",
          pick: "hash", offset, agent_key: agentKey,
          need_tokens: needTokens, ctx_now: ctxNow,
          ctx_pick: contextOf(admitted, pick.provider, pick.model),
        })
      } catch (e) {
        log("prompt hook: деградация", String(e))
      }
    })

    // experimental.model.resolve: primary — sticky (не трогаем); compaction/title —
    // дешёвая модель ТОГО ЖЕ провайдера (иначе unavailable).
    await ctx.session.hook("experimental.model.resolve", async (event: any) => {
      if (DISABLED) return
      try {
        const ev = asRecord(event)
        if (ev.kind === "primary") return // sticky: selected уже наш выбор
        const model = asRecord(ev.model)
        const providerID = String(model.providerID ?? "")
        if (!providerID) return
        // Большую историю сводит только сильная модель: дешёвая «fast» упирается
        // в лимит вывода и сводка обрывается («Compaction summary reached the
        // output token limit» — дефект 11.12, п.42). Порог 100k — эмпирический:
        // до него сводка дешёвой моделью проходит.
        let needTokens = 0
        try {
          const sid = String(ev.sessionID ?? "")
          if (sid) needTokens = await sessionNeed(ctx, sid)
        } catch {}
        const cheap = (routing?.candidates["fast"] ?? []).find(
          (c) => c.provider === providerID && permits(admitted, c.provider, c.model, "fast") && enabled(c.provider, c.model),
        )
        if (cheap && cheap.model !== model.id) {
          // Компакция и заголовки НЕ уходят на модель с меньшим окном (дефект 10.12:
          // сессия на 1M переключалась на 32k-модель и падала в компакцию).
          // Оба контекста должны быть известны и не уменьшаться.
          const ctxNow = contextOf(admitted, providerID, model.id)
          const ctxCheap = contextOf(admitted, cheap.provider, cheap.model)
          const bigHistory = needTokens >= 100_000
          if (!bigHistory && ctxNow !== null && ctxCheap !== null && ctxCheap >= ctxNow) {
            ev.model = { providerID, id: cheap.model }
            // D5: проба факта — видно в логе сервера, что мутация применилась
            log("model.resolve kind=", ev.kind, "→", providerID, cheap.model)
          } else {
            log("model.resolve kind=", ev.kind, "остаётся на сильной модели (need=", needTokens, ")")
          }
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
        // Текущая модель сессии — общий шаг для обеих веток (откат и failover).
        const cur = asRecord(ev.model)
        const curProvider = String(cur.providerID ?? "")
        const curModel = String(cur.id ?? "")
        const curVariant = (cur.variant ?? null) as string | null
        // Дневной лимит/429: откат на модель до переключения + карантин до сброса
        const errText = String(ev.error?.message ?? ev.error ?? ev.message ?? "")
        const failClass = classifyFailure(errText)
        // spend-cap не лечится повтором: фолбэк и карантин по длинному TTL.
        const limitHit = failClass === "rate_limit" || failClass === "spend_cap"
        const prev = st.prev
        if (limitHit && prev) {
          let needNow = 0
          try { needNow = await sessionNeed(ctx, sessionID) } catch {}
          if (curProvider && curModel) {
            const resetMs = parseResetMs(errText)
            // время сброса от провайдера — источник; иначе порог по типу ошибки
            const ttl = resetMs ? Math.max(60_000, resetMs - Date.now())
              : failClass === "auth" ? AUTH_TTL_MS
              : failClass === "rate_limit" ? LIMIT_TTL_MS
              : failClass === "spend_cap" ? AUTH_TTL_MS
              : TIMEOUT_TTL_MS
            quarantine(curProvider, curModel, ttl)
          }
          // Откат на прежнюю модель — тоже только если её окно вмещает историю (п.42).
          const backCtx = contextOf(admitted, prev.providerID, prev.id)
          const canBack = fitsContext(backCtx, needNow)
          if (canBack) {
            try {
              await ctx.session.switchModel({ sessionID, model: { providerID: prev.providerID, id: prev.id } })
            } catch {}
            sessionState.set(sessionID, { ...st, index: 0 })
            persist()
            journal({
              ts: Math.floor(Date.now() / 1000), session_id: sessionID,
              agent: st.role, class: st.role, role: st.role,
              from_provider: curProvider || null, from_model: curModel || null,
              to_provider: prev.providerID, to_model: prev.id,
              reason: "failover", error: "rate_limit",
              need_tokens: needNow, ctx_prev: backCtx,
            })
            ev.decision = { retry: true, delay: 0 }
          } else {
            // Прежняя модель меньше занятого — откат не делаем, идём по списку ниже.
            journal({
              ts: Math.floor(Date.now() / 1000), session_id: sessionID,
              agent: st.role, class: st.role, role: st.role,
              from_provider: curProvider || null, from_model: curModel || null,
              to_provider: null, to_model: null, reason: "skip", guard: "rollback_context",
              need_tokens: needNow, ctx_prev: backCtx,
            })
          }
          if (canBack) return
        }
        const list = pickCandidates(routing, st.role, admitted, enabled)
        // Failover тоже не должен уводить на меньшее окно: сессия с историей
        // упадёт в компакцию (п.42). Берём следующего кандидата, который влезает.
        let needTokens = 0
        try { needTokens = await sessionNeed(ctx, sessionID) } catch {}
        const ctxNow = curProvider && curModel ? contextOf(admitted, curProvider, curModel) : null
        const next = list
          .slice(st.index + 1)
          .find((c) =>
            fitsContext(contextOf(admitted, c.provider, c.model), needTokens) &&
            (!curProvider || mayShrink(ctxNow, contextOf(admitted, c.provider, c.model))),
          )
        if (next) {
          st.index = list.indexOf(next)
          sessionState.set(sessionID, st)
          persist()
          const carryVariant = pickVariant(ctx, curProvider, curModel, curVariant, next.provider, next.model)
        await ctx.session.switchModel({
            sessionID,
            model: { providerID: next.provider, id: next.model, ...(carryVariant ? { variant: carryVariant } : {}) },
          })
          ev.decision = { retry: true, delay: 0 }
          journal({
            ts: Math.floor(Date.now() / 1000), session_id: sessionID,
            agent: st.role, class: st.role, role: st.role,
            from_provider: curProvider || null, from_model: curModel || null,
            to_provider: next.provider, to_model: next.model,
            reason: "failover",
            need_tokens: needTokens, ctx_now: ctxNow,
            ctx_next: contextOf(admitted, next.provider, next.model),
          })
        } else {
          journal({
            ts: Math.floor(Date.now() / 1000), session_id: sessionID,
            agent: st.role, class: st.role, role: st.role,
            from_provider: curProvider || null, from_model: curModel || null,
            to_provider: null, to_model: null, reason: "skip", guard: "failover_context",
            need_tokens: needTokens, ctx_now: ctxNow,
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
        const model = asRecord(ev.model)
        const provider = String(model.providerID ?? "")
        const modelId = String(model.id ?? "")
        const body = String(ev.response?.body ?? ev.body ?? "")
        if (provider && modelId && /daily usage limit/i.test(body)) {
          const resetMs = parseResetMs(body)
          quarantine(provider, modelId, resetMs ? Math.max(60_000, resetMs - Date.now()) : DEFAULT_LIMIT_MS)
          journal({
            ts: Math.floor(Date.now() / 1000), session_id: null,
            agent: null, class: null, role: null,
            from_provider: provider, from_model: modelId,
            to_provider: null, to_model: null,
            reason: "quarantine", error: "rate_limit",
          })
        }
        if (status === 429 || status >= 500) {
          if (provider) degraded.set(provider, Date.now() + DEGRADE_TTL_MS)
        }
      } catch (e) {
        log("http.response: деградация", String(e))
      }
    })
  },
})

// Тестируемость без загрузки плагина: чистые функции наружу (загрузчик берёт
// только default, дополнительные экспорты ему не мешают).
export const __test = { parseResetMs, isQuarantined, quarantine, parseRouting }
