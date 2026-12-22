#!/usr/bin/env bash
# Проба плагина ротатора без включения в живой слой:
#  - general-промпт не должен уходить в review-кандидат (amd, дневной лимит);
#  - на «Daily usage limit» — откат на модель до переключения (пин) и строка
#    failover/rate_limit в журнале.
# Плагин берётся из plugins-disabled (замороженная копия), волт — во временном
# каталоге, живой journal не трогается.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
PLUGIN="$REPO/opencode-global/.config/opencode/plugins-disabled/rotator-router.ts.disabled"
VAULT_SRC="${ROTATOR_VAULT:-$HOME/Projects/OpenCode-Vault}"
R="$(mktemp -d /tmp/opencode/rprobe.XXXXXX)"
mkdir -p "$R/node_modules/@opencode/plugin" "$R/vault/control-plane/routing" "$R/vault/control-plane/telemetry"
printf '%s\n' 'export const Plugin = { define: (spec) => spec }' > "$R/node_modules/@opencode/plugin/index.js"
cp "$PLUGIN" "$R/rotator.ts"
cp "$VAULT_SRC"/control-plane/routing/routing.yaml "$R/vault/control-plane/routing/"
cp "$VAULT_SRC"/control-plane/routing/pool.json "$R/vault/control-plane/routing/"
cp "$VAULT_SRC"/control-plane/routing/admission.json "$R/vault/control-plane/routing/"
cat > "$R/probe.ts" <<'TS'
import plugin from "./rotator.ts"
const calls: any[] = []
let hooks: Record<string, Function> = {}
const ctx = {
  session: {
    get: async () => ({ agent: "general", model: { providerID: "amd-radeon", id: "DeepSeek-V4-Flash" } }),
    switchModel: async (a: any) => { calls.push(a) },
    hook: (name: string, fn: Function) => { hooks[name] = fn },
  },
  experimental: { generate: { text: async () => ({ text: "review" }) } },
}
await plugin.setup(ctx)
const base: any = { sessionID: "s1", prompt: { text: "Что такое столица Франции?" } }
await hooks["prompt"](base)
const afterPrompt = calls.at(-1)?.model
if (!afterPrompt) throw new Error("prompt hook не переключил модель")
if (afterPrompt.providerID === "amd-radeon") throw new Error("general ушёл в review-кандидат: " + JSON.stringify(afterPrompt))
const ev: any = {
  sessionID: "s1",
  model: { providerID: afterPrompt.providerID, id: afterPrompt.id },
  error: { message: "Daily usage limit exceeded: at most 1 pt per day (Beijing time) for this key. It resets at 2026-12-08 16:00 UTC" },
}
await hooks["retry"](ev)
const afterRetry = calls.at(-1)?.model
if (!afterRetry || afterRetry.providerID !== "amd-radeon") throw new Error("нет откатa на пин: " + JSON.stringify(afterRetry))
if (!ev.decision) throw new Error("decision не выставлен")
console.log("OK general→", afterPrompt.providerID + "/" + afterPrompt.id, "| лимит→ откат на", afterRetry.providerID + "/" + afterRetry.id)
TS
cd "$R" && ROTATOR_VAULT="$R/vault" bun run probe.ts
echo "── журнал пробы ──"
cat "$R/vault/control-plane/telemetry/switch-journal.jsonl"
echo "── временный каталог: $R (удалить вручную после просмотра) ──"
