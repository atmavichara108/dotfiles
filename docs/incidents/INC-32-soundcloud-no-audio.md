---
type: Incident
id: INC-32
title: "SoundCloud не воспроизводит звук в Chromium, YouTube работает"
status: resolved-diagnosis
date: 2026-12-16
---

# INC-32 — SoundCloud: нет звука в Chromium

## Symptom

У владельца в Chromium в SoundCloud нет звука. YouTube воспроизводит звук.
На самом SoundCloud громкость на максимуме, системный sink не muted.

## Repro

1. Открыта вкладка SoundCloud с треком (`Stream ... | Listen to music... — Chromium`).
2. В PipeWire нет никакого sink-input Chromium.
3. Единственный sink-input: `Strawberry` (`Mute: no`, volume 100%).
4. Системный sink: `Mute: no`, volume 50%.

Проверка после пробела на странице: Chrome sink-input не появляется.

## Root cause

Не установлено на стороне PipeWire/OS: системный звук и mute работают, а
Chromium сейчас не создает выходной sink для SoundCloud. Следовательно,
плеер не дошёл до состояния воспроизведения; возможный предмет на стороне
браузера: tab paused/muted, блокировка плеера страницы или остановлен трек.

Системный sink и Strawberry не являются root cause: sink не muted, volume нормальный.

## Fix

Не изменены настройки ОС и профиля. Для живого проигрывания нужен явно запущенный
текущей вкладкой поток:

1. Открыть страницу трека в Chrome и нажать Play **прямо в плеере SoundCloud**.
2. Проверить справа от названия вкладки значок динамика/Audio — не должно быть
   перечёркнутого динамика или mute-иконки.
3. В меню вкладки (правый клик) убедиться, что `Mute site`/`Mute tab` не включён.
4. В SoundCloud нажать на плеер и проверить, что он переходит в состояние Playing
   (вкл. полоска времени двигается).

Если после нажатия Play Chromium sink-input всё ещё не появляется — это дефект
самой вкладки/профиля или блокировки, и его надо фиксить перезапуском вкладки,
профиля или блокировщиком расширений — отдельно от звукового стека.

## Evidence

```
pactl list short sink-inputs
  3531234 ... application.name=Strawberry ... Mute:no

pactl get-sink-mute @DEFAULT_SINK@
  Mute: no

pactl get-sink-volume @DEFAULT_SINK@
  50%

wmctrl -l
  Stream ... – Chromium (SoundCloud)

после key=Space на странице: Chromium sink-input не появился
```

## Status

`resolved-diagnosis` — системная часть исключена; конкретный плеер-поток не
запущен, поэтому точечный fix OS не требуется. Смена профиля/вкладки — отдельная
задача после факта, а не системный миксер.
