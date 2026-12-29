// ~/.config/opencode/lib/exfil-guard-helpers.js
// Чистые функции гейта exfil (детерминированные, покрываются node --test).

export function hasExfilMarker(cmd) {
  // Вердикт СБ 9249ee964528 (вариант 1): маркер — ТОЛЬКО явный префикс
  // команды (`EXFIL_OK=1 …` / `env EXFIL_OK=1 …`). В середине, после `;`/`&&`
  // или без команды после знака = — это текст, не обход.
  if (typeof cmd !== "string") return false
  const t = cmd.replace(/^[ \t]+/, "")
  return /^EXFIL_OK=1\s/.test(t) || /^env\s+EXFIL_OK=1\s/.test(t)
}

/**
 * Вырезает тела heredoc из shell-команды: данные (markdown/YAML-правила,
 * примеры с токенами curl/wget/ssh) не являются исполняемым сетевым вызовом,
 * а детектор exfil-gate матчит текст всей команды (дефект ЦУ
 * cu-fix-ic-exfil-heredoc-1229: блок на heredoc с `"curl *": deny`).
 *
 * Поддержка: <<WORD, <<-WORD, <<'WORD', <<\WORD (тело пропускается до строки,
 * равной WORD); `<<<` (here-string) — не трогаем: это аргумент команды и
 * остаётся под проверкой. Вложенных heredoc не бывает; нескольких — бывает.
 */
export function stripHeredocs(cmd) {
  if (typeof cmd !== "string" || !cmd.includes("<<")) return cmd
  const lines = cmd.split("\n")
  const out = []
  let delim = null
  for (const line of lines) {
    if (delim === null) {
      const m = line.match(/<<-?\s*(?:['"\\]?)([A-Za-z_]\w*)(?:['"\\]?)\s*(?:$|[^\w<])/)
      if (m) {
        delim = m[1]
        out.push(line)
        continue
      }
      out.push(line)
    } else {
      if (line.trim() === delim) {
        delim = null
        out.push(line)
      }
      // строки тела heredoc — данные, не выводим
    }
  }
  return out.join("\n")
}