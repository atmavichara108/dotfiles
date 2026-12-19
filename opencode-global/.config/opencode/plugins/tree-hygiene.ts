// ~/.config/opencode/plugins/tree-hygiene.ts
// Принуждение к чистому дереву при параллельной работе (правило фазы 4).
// Дополняет main-protector (тот держит main-коммиты и hot-files):
//   tree-hygiene — грязное дерево НЕ переживает смену ветки/контекста.
//
// Что блокирует (tool.execute.before):
//   1. `git switch` / `git checkout <ref>` при грязном worktree → throw:
//      агент обязан закоммитить свой сюжет в task-ветку или уложить в stash
//      ДО переключения. Иначе работы разных потоков слипаются в чужой ветке.
//   2. `git stash push` без `-m` при грязном дереве → throw: stash без
//      сообщения = безымянный мусор, из которого потом не разобрать сюжеты.
//   3. `git commit` в ветку, заявленную ДРУГОЙ живой сессией → throw:
//      сверка с реестром владения (git-config чекаута, общий для opencode,
//      mcode и человека). Своя ветка — всегда можно; чужая свежая заявка —
//      только с CLAIM_OK=1 в команде (осознанный обход, как MIXED_OK).
//
// Реестр: branch.<name>.owner = sessionID, branch.<name>.claimedAt = epoch.
// Пишут: branch-auto (при создании ref) и этот же гейт (при switch).
// TTL заявки — 24ч (как heartbeat ADR-014): протухла — чужой больше нет.
// Fail-open: любая ошибка разведки → разрешить (как main-protector).
//
// Обход (осознанный): TREE_HYGIENE=1 в окружении.
// Формат: V2 (OpenCode 2.0.18). После апгрейда рантайма остальные плагины
// мигрируются в этот же формат (см. main-protector.ts).

import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { readFile, stat } from "node:fs/promises"
import { join } from "node:path"

// Форма `git -C <path> switch ...` тоже ловится: commandDirectory её уже
// понимает (см. gitC), но прежний регексп требовал switch сразу после git —
// и `git -C` проходил мимо и замка, и проверки грязного дерева (дефект 18.12).
const SWITCH_RE = /\bgit(?:\s+-C\s+\S+)?\s+(switch|checkout)\b(?![^\n]*\s--\s)/
const HAS_REF_RE = /\bgit(?:\s+-C\s+\S+)?\s+(switch|checkout)\s+(-[a-zA-Z]+\s+)*([a-zA-Z0-9_./-]+)/
const STASH_RE = /\bgit\s+stash\s+push\b/
const COMMIT_RE = /\bgit\s+commit\b/
const CLAIM_TTL_SEC = 24 * 60 * 60 // как heartbeat ADR-014

function sh(args: string[], cwd: string): Promise<string> {
  return new Promise((resolve, reject) => {
    execFile("git", args, { cwd }, (err, out) =>
      err ? reject(err) : resolve(String(out).trim()),
    )
  })
}

// --- разбор команды: данные ≠ команда -------------------------------------
// Дефект 11.12 (ЦУ): COMMIT_RE сканировал сырую строку, включая тело heredoc и
// кавычки, — команда записи файла с примером «git commit» в тексте отвергалась.
// И гейт 3 брал ветку каталога СЕССИИ, а не каталога команды: коммит в main из
// чужого worktree получал отказ по чужой заявке.
function stripHeredocs(cmd: string): string {
  return cmd.replace(/<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?[^\n]*\n[\s\S]*?^\s*\1\s*$/gm, " ")
}

function stripQuoted(cmd: string): string {
  // содержимое кавычек — данные (сообщение коммита, echo-текст)
  return cmd.replace(/'(?:[^'\\]|\\.)*'/g, "''").replace(/"(?:[^"\\]|\\.)*"/g, '""')
}

function executablePart(cmd: string): string {
  return stripQuoted(stripHeredocs(cmd))
}

function expandHome(p: string): string {
  if (p === "~") return process.env.HOME ?? p
  if (p.startsWith("~/")) return join(process.env.HOME ?? "", p.slice(2))
  return p
}

// Каталог, в котором реально выполнится команда: последний `cd <path>` или
// каталог сессии. Только для чтения (никаких действий), fail-open.
function commandDirectory(cmd: string, fallback: string): string {
  const parts = stripHeredocs(cmd)
  const re = /(?:^|[;&|]\s*|\bcd\s+)cd\s+([^\s;&|]+)/g
  const cdRe = /(?:^|[;&|]\s*)cd\s+([^\s;&|]+)/g
  let m: RegExpExecArray | null
  let target = ""
  while ((m = cdRe.exec(parts)) !== null) target = m[1]
  if (!target) {
    // `git -C <path>` — явный каталог другого дерева/worktree
    const gitC = /\bgit\s+-C\s+(?:"([^"]+)"|'([^']+)'|([^\s;&|]+))/.exec(parts)
    if (gitC) target = gitC[1] || gitC[2] || gitC[3] || ""
  }
  if (!target) return fallback
  target = target.replace(/^["']|["']$/g, "")
  const abs = target.startsWith("/") || target.startsWith("~") ? expandHome(target) : join(fallback, target)
  return abs
}

async function currentBranchName(directory: string): Promise<string | null> {
  try {
    const br = await sh(["symbolic-ref", "--short", "-q", "HEAD"], directory)
    return br || null
  } catch {
    return null
  }
}

// Запись владения при переключении. Только ветки (не main/master, не SHA).
// Fail-open: реестр — помощь, throw только у гейтов ниже.
async function claimOnSwitch(directory: string, ref: string, sessionID: string): Promise<void> {
  try {
    if (!sessionID) return
    if (ref === "main" || ref === "master") return
    if (/^[0-9a-f]{7,40}$/.test(ref)) return
    if (!/^[A-Za-z0-9_./-]+$/.test(ref)) return
    await sh(["config", `branch.${ref}.owner`, sessionID], directory)
    await sh(["config", `branch.${ref}.claimedAt`, String(Math.floor(Date.now() / 1000))], directory)
  } catch {
    // молча: не смогли записать — гейт коммита всё равно проверит по тому, что есть
  }
}

async function branchOwner(directory: string, branch: string): Promise<{ owner: string; fresh: boolean } | null> {
  try {
    const owner = await sh(["config", "--get", `branch.${branch}.owner`], directory)
    if (!owner) return null
    let fresh = true
    try {
      const at = Number(await sh(["config", "--get", `branch.${branch}.claimedAt`], directory))
      if (Number.isFinite(at) && at > 0) {
        fresh = Date.now() / 1000 - at < CLAIM_TTL_SEC
      }
    } catch {
      fresh = true // штампа нет (ручная заявка) — считаем живой
    }
    return { owner, fresh }
  } catch {
    return null // заявки нет — ветка ничья
  }
}

// Свои ветки сессии (для подсказки «куда вернуться»).
async function myBranches(directory: string, sessionID: string): Promise<string[]> {
  try {
    const out = await sh(["config", "--get-regexp", `^branch\\..*\\.owner$`], directory)
    const mine: string[] = []
    for (const line of out.split("\n")) {
      const m = /^branch\.(.+)\.owner\s+(\S+)\s*$/.exec(line)
      if (m && m[2] === sessionID && m[1] !== "main" && m[1] !== "master") {
        mine.push(m[1])
      }
    }
    return mine.slice(0, 5)
  } catch {
    return []
  }
}

// Замок проекта (branch-guard.py, конвенция PermaPark): один каталог — одна
// ветка. Без него гейт защищает только «своё» дерево, а три сессии в одном
// каталоге уводят ветку друг у друга (инцидент 11.12). Читаем только; при
// отсутствии/битом замке — fail-open (новых запретов не добавляем).
type ProjectLock = { session?: string; branch?: string; at?: string; ts?: number }

async function isDir(p: string): Promise<boolean> {
  try {
    return (await stat(p)).isDirectory()
  } catch {
    return false
  }
}

async function gitDirOf(directory: string): Promise<string | null> {
  const dotGit = join(directory, ".git")
  try {
    const st = await stat(dotGit)
    if (st.isDirectory()) return dotGit
    const text = await readFile(dotGit, "utf8")
    const m = /^gitdir:\s*(.+)$/m.exec(text)
    if (m) {
      const gd = m[1].trim()
      return gd.startsWith("/") ? gd : join(directory, gd)
    }
  } catch {
    return null
  }
  return null
}

// TTL замка: мёртвая сессия не запирает дерево навсегда (заявка ЦУ 17.12,
// addendum СБ: «readProjectLock не имеет TTL — замок ушедшей сессии блокирует
// всех»). Возраст замка (ts) старше TTL → замок игнорируется + строка в лог;
// замок без ts — считаем живым (fail-safe для блокировки, не ослабляем).
const LOCK_TTL_MS = Number(process.env.TREE_HYGIENE_LOCK_TTL_HOURS ?? 24) * 3600 * 1000

function lockIsStale(lock: ProjectLock): { stale: boolean; ageMs: number | null } {
  const ts = Number(lock.ts ?? 0)
  if (!Number.isFinite(ts) || ts <= 0) return { stale: false, ageMs: null }
  const ageMs = Date.now() - ts * 1000
  return { stale: ageMs > LOCK_TTL_MS, ageMs }
}

async function readProjectLock(directory: string): Promise<ProjectLock | null> {
  const override = process.env.PROJECT_BRANCH_LOCK
  const gd = override ? null : await gitDirOf(directory)
  const candidates = [override, gd ? join(gd, "pp-branch.lock") : null].filter(
    (x): x is string => !!x && x.length > 0,
  )
  for (const path of candidates) {
    try {
      const raw = await readFile(path, "utf8")
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === "object") {
        const lock = parsed as ProjectLock
        const { stale, ageMs } = lockIsStale(lock)
        if (stale) {
          const ageH = ageMs !== null ? Math.round(ageMs / 3600000) : "?"
          console.log(
            `[tree-hygiene] замок дерева ${path} протух (возраст ${ageH}ч > TTL ` +
              `${Math.round(LOCK_TTL_MS / 3600000)}ч; владелец ${lock.session ?? "?"}) — игнорирую, смена ветки разрешена`,
          )
          return null
        }
        return lock
      }
    } catch {
      // нет замка / битый — не повод блокировать (fail-open)
    }
  }
  if (override && !(await isDir(override))) return null
  return null
}

async function isDirty(directory: string): Promise<boolean> {
  try {
    const stdout = await new Promise<string>((resolve, reject) => {
      execFile(
        "git",
        ["status", "--porcelain"],
        { cwd: directory },
        (err, out) => (err ? reject(err) : resolve(out)),
      )
    })
    // Грязное = только tracked-изменения (M/A/D/R…): они ломают switch.
    // Untracked (??) switch не блокируют механически (git сам упрётся, если
    // checkout их перезапишет) — иначе чужой .mcode вечно держит всех.
    return stdout
      .split("\n")
      .some((line) => line.length > 0 && !line.startsWith("??"))
  } catch {
    return false // fail-open
  }
}

export default Plugin.define({
  id: "tree-hygiene",
  async setup(ctx) {
    const directory = ctx.location.directory

    await ctx.tool.hook("execute.before", async (event: { tool?: string; sessionID?: string; input?: unknown }) => {
      try {
        if (process.env.TREE_HYGIENE === "1") return
        const tool = String(event?.tool ?? "").toLowerCase()
        // V2: инструмент "shell"; "bash" — для совместимости.
        if (tool !== "bash" && tool !== "shell") return

        const cmd = String((event.input as Record<string, unknown>)?.command ?? "")
        const sessionID = String((event as Record<string, unknown>)?.sessionID ?? "")
        // Данные (heredoc, кавычки) в детект не входят; ветка — каталога команды.
        const code = executablePart(cmd)
        const workDir = commandDirectory(cmd, directory)

        if (STASH_RE.test(code) && !/-m(\s|=)/.test(code) && !/--message/.test(code)) {
          throw new Error(
            "TreeHygiene: git stash push требует -m <сообщение> — безымянный stash невозможно разобрать при параллельной работе",
          )
        }

        if (SWITCH_RE.test(code) && HAS_REF_RE.test(code)) {
          // Замок проекта: ветку держит другая живая сессия — отказ ДО git.
          const lock = await readProjectLock(workDir)
          if (lock && lock.session && lock.session !== "?" && lock.session !== sessionID) {
            throw new Error(
              `TreeHygiene: дерево проекта держит другая сессия (ветка '${lock.branch ?? "?"}', ` +
                `владелец ${lock.session}${lock.at ? `, с ${lock.at}` : ""}) — смена ветки запрещена. ` +
                `Освобождение владельцем: python3 tools/branch-guard.py release --as <sid>. ` +
                `Своя ветка: python3 tools/branch-guard.py acquire <ветка> --as ${sessionID || "<sid>"}. ` +
                `Осознанный обход: TREE_HYGIENE=1.`,
            )
          }
          if (await isDirty(workDir)) {
            throw new Error(
              "TreeHygiene: грязное дерево — закоммить свой сюжет в task-ветку или уложи в именованный stash ДО смены ветки (TREE_HYGIENE=1 для осознанного обхода)",
            )
          }
          // Чисто: фиксируем владение (реестр виден всем backend'ам и человеку).
          const ref = (HAS_REF_RE.exec(code)?.[3] ?? "").trim()
          if (ref) await claimOnSwitch(workDir, ref, sessionID)
        }

        // Гейт 3: коммит в чужую живую ветку. main/master — за pre-commit.
        if (COMMIT_RE.test(code) && !/CLAIM_OK=1/.test(code)) {
          const br = await currentBranchName(workDir)
          if (br && br !== "main" && br !== "master") {
            const claim = await branchOwner(workDir, br)
            if (claim && claim.fresh && claim.owner !== sessionID) {
              const mine = await myBranches(workDir, sessionID)
              const hint = mine.length
                ? `Твои ветки: ${mine.join(", ")}. Вернись: git switch ${mine[0]}.`
                : "Своей заявки не вижу — создай ветку через /branch и работай в ней."
              throw new Error(
                `TreeHygiene: ветка '${br}' заявлена другой живой сессией (владелец ${claim.owner}). ` +
                hint + " Осознанный обход: CLAIM_OK=1 git commit ...",
              )
            }
          }
        }
      } catch (err) {
        if (err instanceof Error && err.message.startsWith("TreeHygiene:")) {
          throw err
        }
        console.error(`[tree-hygiene] guard check failed: ${err}`)
      }
    })
  },
})
