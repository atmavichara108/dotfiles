#!/bin/bash
# dual-right.sh <external-output> — внешний монитор справа от ноутбука.
# Принимает имя output (DP-3, HDMI-1-1 и т.д.) — не завязано на порт.
EXT="${1:-}"
if [[ -z "$EXT" ]]; then
    echo "Usage: dual-right.sh <output>" >&2
    exit 2
fi
xrandr --dpi 192 \
  --fb 7680x2160 \
  --output eDP-1-1 --mode 3840x2160 --pos 0x0 --primary \
  --output "$EXT" --mode 1920x1080 --rate 74.97 --scale 2x2 --pos 3840x0 --panning 3840x2160+3840+0
