---
type: Incident
id: INC-32
title: "SoundCloud не воспроизводит звук в Chromium, YouTube работает"
status: resolved
date: 2026-12-16
---

# INC-32 — SoundCloud: нет звука в Chromium

## Symptom

В основном Chromium на вкладке SoundCloud не воспроизводился звук.
Системный sink не был muted, Strawberry был активен.

## Repro

1. Открыт основной Chromium с Profile 1 и существующей вкладкой SoundCloud.
2. До запуска плеера в PipeWire отсутствовал Chromium sink-input.
3. Системный sink был не muted, громкость 50%.
4. После запуска мини-плеера кнопкой `Play current` появился sink-input
   Chromium и загрузились HLS-потоки `cf-hls-media.sndcdn.com`.

## Root cause

До запуска плеера не создавался аудиопоток SoundCloud в Chromium.
Таймлайн и видимый индикатор состояния не гарантировали активный media sink:
страница могла отображать плеер, но трек оставался остановлен.

Системный микшер не был причиной: sink не muted, а YouTube и Strawberry работали.
Изменение прокси не требуется; SOCKS-прокси остался включённым.

## Music-player regression

Запуск Chromium-плеера в момент общего media-session не является изменением
микшера или его правилами: Chromium получил отдельный sink-input. В одном
промежуточном снимке Strawberry оказался `Corked=yes` одновременно с активным
Chromium; это временное media-session/pipewire-состояние, а не удалённый sink
или mute системного выхода.

После остановки Chromium подтверждено: Strawberry снова `Corked=no`,
`Mute=no`, sink-input активен, `playerctl strawberry = Playing`.

## Fix

Точечно запущен `Play current` в мини-плеере открытой вкладки SoundCloud.
Профиль и SOCKS-прокси не менялись.

## Evidence

```
До запуска:
  pactl list short sink-inputs
  3531234 ... application.name=Strawberry

После Play current:
  3629319 ... application.name=Chromium
  Mute: no
  Volume: 100%
  Corked: no
  title: PsyTo - Summer Sun in Sring - 2015.mp3

CDP DOM:
  Pause current — активное состояние плеера
  media=[] — SoundCloud использует HLS/WebAudio слой

Network:
  api-v2.soundcloud.com/media/soundcloud:tracks:.../stream/hls
  cf-hls-media.sndcdn.com ...

Chromium process:
  --proxy-server=socks5://127.0.0.1:10808
```

## Status

`resolved` — в основном Chromium появился активный Chromium sink-input,
трекинг SOCKS-прокси сохранён, временный браузер не используется.
