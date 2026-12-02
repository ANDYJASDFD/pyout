#!/data/data/com.termux/files/usr/bin/bash
# PyOut helper: run this in a second Termux session (outside Ubuntu) and leave it open.
# It speaks for pyttsx3 and answers location requests for plyer.gps.
D="${PYOUT_DIR:-${PREFIX:-/data/data/com.termux/files/usr}/var/lib/proot-distro/installed-rootfs/ubuntu/root/.pyout}"
Q="$D/tts.q"
mkdir -p "$D"; touch "$Q"
# location: the runner writes loc.req, we answer with loc.json
( while true; do
    if [ -f "$D/loc.req" ]; then
      P=$(cat "$D/loc.req" 2>/dev/null); rm -f "$D/loc.req"
      [ -z "$P" ] && P=network
      termux-location -p "$P" > "$D/loc.tmp" 2>/dev/null && mv "$D/loc.tmp" "$D/loc.json"
    fi
    sleep 0.4
  done ) &
LOCPID=$!
trap 'kill $LOCPID 2>/dev/null' EXIT
echo "PyOut helper running (speech + location). Leave this session open."
tail -n0 -F "$Q" 2>/dev/null | while IFS=$'\t' read -r r t; do
  [ -n "$t" ] && termux-tts-speak -r "$r" "$t"
done
