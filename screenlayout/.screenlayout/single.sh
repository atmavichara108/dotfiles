#!/bin/bash
# single.sh — только встроенный экран, все внешние отключены.
# Не завязано на имя порта: отключает каждый connected внешний output.
xrandr --output eDP-1-1 --mode 3840x2160 --primary --dpi 192 \
  --fb 3840x2160 --panning 0x0
for out in $(xrandr --query | awk '/ connected/ {print $1}' | grep -v '^eDP-'); do
    xrandr --output "$out" --off
done
