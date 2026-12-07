#!/usr/bin/env bash
# Prayer Lock installer — adhan, iqamah lock screen, top-bar prayer times.
# Run as your normal user (NOT with sudo):  ./install.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/prayer-lock"
EXT_UUID="prayer-times@prayerlock.local"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$EXT_UUID"
SERVICE_DIR="$HOME/.config/systemd/user"

bold()  { printf '\033[1m%s\033[0m\n' "$*"; }
info()  { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn()  { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()   { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
ask()   { local p="$1" d="${2:-}" a; read -r -p "  $p${d:+ [$d]}: " a || true; echo "${a:-$d}"; }

[[ $EUID -eq 0 ]] && die "Don't run this with sudo — run it as your normal user (it will ask for sudo only to install packages)."
[[ "$(uname -s)" == "Linux" ]] || die "Prayer Lock only works on Linux."

echo
bold "🕌  Prayer Lock installer"
echo

# ---------------------------------------------------------------- 1. packages
bold "1/6  Checking required packages"
missing=()
python3 -c "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk" 2>/dev/null \
  || missing+=(python3-gi gir1.2-gtk-4.0)
command -v ffplay      >/dev/null || missing+=(ffmpeg)
command -v ffmpeg      >/dev/null || missing+=(ffmpeg)
command -v notify-send >/dev/null || missing+=(libnotify-bin)
command -v wpctl       >/dev/null || missing+=(wireplumber)
command -v curl        >/dev/null || missing+=(curl)
if ((${#missing[@]})); then
  mapfile -t missing < <(printf '%s\n' "${missing[@]}" | sort -u)
  if command -v apt-get >/dev/null; then
    warn "Installing: ${missing[*]}"
    sudo apt-get update -qq && sudo apt-get install -y "${missing[@]}"
  elif command -v dnf >/dev/null; then
    warn "Fedora detected — installing equivalents"
    sudo dnf install -y python3-gobject gtk4 ffmpeg libnotify wireplumber curl
  elif command -v pacman >/dev/null; then
    warn "Arch detected — installing equivalents"
    sudo pacman -S --needed --noconfirm python-gobject gtk4 ffmpeg libnotify wireplumber curl
  else
    die "Please install these yourself and re-run: ${missing[*]}"
  fi
fi
info "All packages present"
[[ "${XDG_CURRENT_DESKTOP:-}" == *GNOME* ]] || warn "You're not on GNOME — the lock screen works, but the top-bar times are GNOME only."

# ---------------------------------------------------------------- 2. files
bold "2/6  Copying app files"
mkdir -p "$APP_DIR/audio"
install -m 755 "$SRC/prayer_lock.py" "$APP_DIR/prayer_lock.py"
mkdir -p "$HOME/.local/bin"
ln -sf "$APP_DIR/prayer_lock.py" "$HOME/.local/bin/prayer-lock"
info "Installed to $APP_DIR"

# ---------------------------------------------------------------- 3. config
bold "3/6  Location & calculation method"
if [[ -f "$APP_DIR/config.json" ]] && [[ "${1:-}" != "--reconfigure" ]]; then
  info "Keeping your existing config.json (run ./install.sh --reconfigure to redo this step)"
else
  lat="" lon="" city="" cc=""
  while [[ -z "$lat" ]]; do
    q="$(ask "Your city (e.g. 'Riyadh', 'London', 'Toronto')")"
    [[ -z "$q" ]] && continue
    json="$(curl -fsS --get "https://geocoding-api.open-meteo.com/v1/search" \
            --data-urlencode "name=$q" --data "count=5" --data "language=en" 2>/dev/null || true)"
    mapfile -t results < <(python3 -c '
import json, sys
try: r = json.loads(sys.argv[1]).get("results") or []
except Exception: r = []
for x in r:
    print("\t".join([str(x["latitude"]), str(x["longitude"]), x.get("country_code",""),
        ", ".join(v for v in (x["name"], x.get("admin1",""), x.get("country","")) if v)]))
' "$json")
    if ((${#results[@]} == 0)); then
      warn "Couldn't find that city (or no internet). Enter coordinates manually instead."
      lat="$(ask "Latitude  (e.g. 24.7136)")"; lon="$(ask "Longitude (e.g. 46.6753)")"
      city="$q"; cc="$(ask "Country code (e.g. SA, GB, US)")"
      break
    fi
    for i in "${!results[@]}"; do
      IFS=$'\t' read -r _ _ _ name <<<"${results[$i]}"; echo "     $((i+1))) $name"
    done
    n="$(ask "Pick one (or 0 to search again)" 1)"
    [[ "$n" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#results[@]} )) || continue
    IFS=$'\t' read -r lat lon cc city <<<"${results[$((n-1))]}"
  done

  case "${cc^^}" in
    SA|YE|OM|BH) def="Umm al-Qura" ;;
    US|CA)       def="ISNA" ;;
    EG|SD|LY|SY|LB|JO|IQ|PS) def="Egypt" ;;
    PK|IN|BD|AF|LK|NP) def="Karachi" ;;
    AE)          def="Dubai" ;;
    KW)          def="Kuwait" ;;
    QA)          def="Qatar" ;;
    SG|MY|ID|BN) def="Singapore" ;;
    TR)          def="Turkey" ;;
    FR)          def="France (UOIF)" ;;
    RU)          def="Russia" ;;
    *)           def="Muslim World League" ;;
  esac
  methods=("Umm al-Qura" "Muslim World League" "ISNA" "Egypt" "Karachi" "Dubai" "Kuwait" "Qatar" "Singapore" "Turkey" "France (UOIF)" "Russia")
  echo "  Calculation methods:"
  defn=1
  for i in "${!methods[@]}"; do
    mark=""; [[ "${methods[$i]}" == "$def" ]] && { mark="  ← suggested for your country"; defn=$((i+1)); }
    echo "     $((i+1))) ${methods[$i]}$mark"
  done
  m="$(ask "Method" "$defn")"; [[ "$m" =~ ^[0-9]+$ ]] && (( m >= 1 && m <= ${#methods[@]} )) || m=$defn
  method="${methods[$((m-1))]}"

  asr="Standard"
  [[ "$(ask "Asr: 1) Standard (Shafi'i, Maliki, Hanbali)  2) Hanafi" 1)" == 2 ]] && asr="Hanafi"

  echo "  Minutes between adhan and iqamah (press Enter for the default):"
  f="$(ask "  Fajr" 25)"; d="$(ask "  Dhuhr" 20)"; a="$(ask "  Asr" 20)"; mg="$(ask "  Maghrib" 10)"; is="$(ask "  Isha" 20)"

  adhan="$(ask "Play the adhan out loud at each prayer time? (y/n)" y)"

  python3 - "$SRC/config.example.json" "$APP_DIR/config.json" "$city" "$lat" "$lon" "$method" "$asr" "$adhan" "$f" "$d" "$a" "$mg" "$is" <<'PY'
import json, sys
src, dst, city, lat, lon, method, asr, adhan, *iq = sys.argv[1:]
c = json.load(open(src))
c.update(city=city, latitude=float(lat), longitude=float(lon), method=method, asr_method=asr,
         play_adhan=not adhan.strip().lower().startswith("n"))
c["iqamah_minutes"] = dict(zip(["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha"], map(int, iq)))
json.dump(c, open(dst, "w"), indent=2, ensure_ascii=False)
PY
  info "Saved $APP_DIR/config.json ($city — $method, Asr $asr)"
fi

# ---------------------------------------------------------------- 4. audio
bold "4/6  Downloading the adhan (Masjid al-Haram recordings from archive.org)"
get_adhan() {  # url  start_seconds  out
  local tmp; tmp="$(mktemp --suffix=.mp3)"
  if curl -fsSL -o "$tmp" "$1"; then
    # trim the silence before the first "Allahu akbar", then make it loud
    ffmpeg -hide_banner -loglevel error -y -ss "$2" -i "$tmp" \
      -af "afade=t=in:d=0.15,loudnorm=I=-10:TP=-1:LRA=11" -ar 44100 -b:a 192k "$3"
    rm -f "$tmp"; return 0
  fi
  rm -f "$tmp"; return 1
}
if [[ -f "$APP_DIR/audio/adhan_loud.mp3" && -f "$APP_DIR/audio/adhan_fajr_loud.mp3" ]]; then
  info "Adhan audio already present"
else
  get_adhan "https://archive.org/download/AlharamAlmakki_20150622_1657/AdhanAlmaghrip5-9-1436.mp3" 2.65 "$APP_DIR/audio/adhan_loud.mp3" \
    && info "Regular adhan ready" || warn "Couldn't download the adhan — put your own mp3 at $APP_DIR/audio/adhan_loud.mp3"
  get_adhan "https://archive.org/download/AdhanAlharamAlmakki/adhanalfajr22101435.mp3" 1.05 "$APP_DIR/audio/adhan_fajr_loud.mp3" \
    && info "Fajr adhan ready" || warn "Couldn't download the Fajr adhan — put your own mp3 at $APP_DIR/audio/adhan_fajr_loud.mp3"
fi

# ---------------------------------------------------------------- 5. service
bold "5/6  Starting the background service"
mkdir -p "$SERVICE_DIR"
cat > "$SERVICE_DIR/prayer-lock.service" <<'EOF'
[Unit]
Description=Prayer Lock (adhan, iqamah and prayer lock screen)
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart=/usr/bin/python3 %h/.local/share/prayer-lock/prayer_lock.py run
ExecStopPost=/usr/bin/python3 %h/.local/share/prayer-lock/prayer_lock.py restore
Restart=always
RestartSec=3

[Install]
WantedBy=graphical-session.target
EOF
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/stop-adhan.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Stop Adhan
Comment=Stop the adhan that is currently playing
Exec=/usr/bin/python3 $APP_DIR/prayer_lock.py stop-adhan
Icon=audio-volume-muted
Terminal=false
Keywords=adhan;azan;prayer;stop;
EOF
systemctl --user daemon-reload
systemctl --user enable prayer-lock.service >/dev/null 2>&1
systemctl --user restart prayer-lock.service
info "Service running (starts automatically every time you log in)"

# ---------------------------------------------------------------- 6. top bar
bold "6/6  Installing the top-bar prayer times (GNOME)"
if command -v gnome-shell >/dev/null; then
  rm -rf "$EXT_DIR"; mkdir -p "$(dirname "$EXT_DIR")"
  cp -r "$SRC/extension/$EXT_UUID" "$EXT_DIR"
  if ! gnome-extensions enable "$EXT_UUID" 2>/dev/null; then
    # brand-new extensions aren't known to GNOME until the next login: add it to the list directly
    current="$(gsettings get org.gnome.shell enabled-extensions)"
    new="$(python3 -c '
import ast, sys
v = sys.argv[1].replace("@as ", "")
l = ast.literal_eval(v) if v.strip() else []
if sys.argv[2] not in l: l.append(sys.argv[2])
print(repr(l))' "$current" "$EXT_UUID")"
    gsettings set org.gnome.shell enabled-extensions "$new"
  fi
  info "Top-bar extension installed — log out and back in to see it"
else
  warn "GNOME Shell not found — skipping the top-bar times"
fi

echo
bold "✅  Done!"
echo
"$APP_DIR/prayer_lock.py" times || true
echo
echo "  Try it:    prayer-lock test-lock     (the lock screen; button unlocks after 10s)"
echo "             prayer-lock test-adhan    (plays the adhan)"
echo "  Settings:  $APP_DIR/config.json"
echo
echo "  ➜ Log out and back in once so the prayer times appear in the top bar."
echo
