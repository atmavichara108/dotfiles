# Единое расписание user-таймеров Корабля (У-5)

- Собрано: 2026-11-20, мандат ic-u5-timers-defer-20261108 (ИЦ), сбор — ЦУ.
- Факт: команды `defer` в `waits.py` НЕТ (проверено по коду: 0 вхождений) —
  пункт мандата про `wid --reason --new-deadline --by` относится к
  несуществующему коду; переформулировка у автора мандата (ИЦ).
- Режим ЧП 14.11: часть фоновых юнитов `disable --now` по слову владельца
  (пометка «ЧП» в колонке зоны).
- Независимость: каждый таймер — отдельный юнит, падение одного остальные не
  останавливает (свойство systemd; именно это и держит «звон от одного падения»).
- Источник: `systemctl --user list-unit-files`, колонка UNIT.

| Таймер | UnitFileState | Зона |
|---|---|---|
| `doctrine-flush.timer` | enabled | служебный контур волта (не трогал) |
| `dvhub-ci-watch.timer` | enabled | зона ДВ-Хаб (не моя) |
| `dvhub-migration-watch.timer` | enabled | зона ДВ-Хаб (не моя) |
| `freela-kwork-mail.timer` | enabled | зона фриланса (carve-out ЧП) |
| `freela-watch.timer` | disabled | зона фриланса (carve-out ЧП) |
| `gatewatch.timer` | linked | инфра (не трогал) |
| `git-prune.timer` | enabled | гигиена git, еженедельно (фикс занятых worktree 16.11, b75ad65) |
| `graph-regen.timer` | enabled | служебный контур волта (не трогал) |
| `gravewalk.timer` | enabled | служебный контур волта (не трогал) |
| `homeostasis-ping.timer` | linked | ЧП: пинги/обходы — disable --now по слову владельца 14.11 |
| `mail-hub-health.timer` | enabled | почтовый контур Корабля (приём IMAP, не трогал) |
| `mail-hub-sync.timer` | enabled | почтовый контур Корабля (приём IMAP, не трогал) |
| `model-watch.timer` | enabled | наблюдение каталогов моделей/релизов (не трогал) |
| `owner-decision-ping.timer` | linked | ЧП: пинги/обходы — disable --now по слову владельца 14.11 |
| `portal-tg-guard-watchdog.timer` | linked | ЧП: сторож портала (58k ошибок/сут) — disable --now 14.11 |
| `probe-rotator.timer` | enabled | пробы провайдеров (Ротация моделей) |
| `probe.timer` | enabled | пробы провайдеров (Ротация моделей) |
| `prod-healthcheck.timer` | linked | инфра (не трогал) |
| `proxy-healthcheck.timer` | enabled | инфра (не трогал) |
| `release-watch.timer` | enabled | наблюдение каталогов моделей/релизов (не трогал) |
| `scrum-round.timer` | disabled | ЧП: пинги/обходы — disable --now по слову владельца 14.11 |
| `session-cop.timer` | enabled | служебное |
| `sys-health.timer` | linked | ЧП: автоподъёмщик падавшего сторожа — disable --now 14.11 |
| `systemd-tmpfiles-clean.timer` | disabled | инфра (не трогал) |
| `tmux-tpm-update.timer` | enabled | инфра (не трогал) |
| `wake-sweep.timer` | enabled | почта: зов линий с непрочитанными (жив намеренно; фикс 18.11: мёртвые адреса по peer-registry не будятся) |
| `wal-cycle.timer` | enabled | инфра (не трогал) |
| `watch-logs.timer` | enabled | наблюдатель журнала (жив намеренно, ошибок не даёт) |
