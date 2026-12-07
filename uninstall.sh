#!/usr/bin/env bash
# Removes Prayer Lock. Your prayer history is kept unless you pass --purge.
set -uo pipefail
EXT_UUID="prayer-times@prayerlock.local"

systemctl --user disable --now prayer-lock.service 2>/dev/null
python3 "$HOME/.local/share/prayer-lock/prayer_lock.py" restore 2>/dev/null   # give shortcuts back
rm -f "$HOME/.config/systemd/user/prayer-lock.service"
systemctl --user daemon-reload

gnome-extensions disable "$EXT_UUID" 2>/dev/null
rm -rf "$HOME/.local/share/gnome-shell/extensions/$EXT_UUID"
rm -f "$HOME/.local/share/applications/stop-adhan.desktop" "$HOME/.local/bin/prayer-lock"
rm -rf "$HOME/.local/share/prayer-lock"

if [[ "${1:-}" == "--purge" ]]; then
  rm -rf "$HOME/.local/state/prayer-lock"
  echo "Prayer Lock removed, including your prayer history."
else
  echo "Prayer Lock removed. Your prayer history is still in ~/.local/state/prayer-lock (use --purge to delete it)."
fi
