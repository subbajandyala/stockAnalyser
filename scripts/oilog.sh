#!/usr/bin/env bash
# Colour view of the OI trend bot log. Usage:
#   bash scripts/oilog.sh            live (tail -f), last 40 lines first
#   bash scripts/oilog.sh 200        live, last 200 lines first
#   bash scripts/oilog.sh trades     buys, exits, open trades and errors (last 4000 log lines)
#   bash scripts/oilog.sh day 2026-12-28   one whole day (days from 28 Dec 2026 carry a date marker)
#   bash scripts/oilog.sh back 1     the latest trading day in the log (today while the market is open), back 2 the one before
#   add nifty or sensex anywhere for one index only, e.g.  bash scripts/oilog.sh nifty   /   back 1 nifty
#   add "trades" after day/back to see only the trades, e.g.  bash scripts/oilog.sh back 1 trades
cd "$(dirname "$0")/.." || exit 1
IDX=""; args=()
for x in "$@"; do case "${x,,}" in nifty|sensex|banknifty) IDX="${x^^}" ;; *) args+=("$x") ;; esac; done
set -- "${args[@]}"
LOG=oi_trend.log
G=$'\e[1;32m'; R=$'\e[1;31m'; Y=$'\e[1;33m'; C=$'\e[36m'; M=$'\e[1;35m'; B=$'\e[1;34m'; D=$'\e[2m'; N=$'\e[0m'
RU=$'\e[4;1;31m'; GU=$'\e[4;1;32m'; W=$'\e[1;37m'   # CE chg red, PE chg green (underlined)
colour() {
  sed -u \
    -e "s/^\(\[[0-9:]*\]\) \(NIFTY\|SENSEX\|BANKNIFTY\) \([0-9.]*\) ·/\1 ${B}\2 spot \3${N} ·/" \
    -e "s/^\(\[[0-9:]*\]\)/${D}\1${N}/" \
    -e "s/\(CE chg [-+−]\?[0-9.,]*\( L\)\?\|calls [-+−][0-9.,]*\( L\)\?\)/${RU}\1${N}/g" \
    -e "s/\(PE chg [-+−]\?[0-9.,]*\( L\)\?\|puts [-+−][0-9.,]*\( L\)\?\)/${GU}\1${N}/g" \
    -e "s/\(COI PCR [0-9.]*\)/${W}\1${N}/g" \
    -e "s/\(BUY CE\|BULLISH\|PUT WRITING\|CALL BUYING\|CALL SHORT COVERING\|LOT 1\|riding\|+₹[0-9,]*\)/${G}\1${N}/g" \
    -e "s/\(BUY PE\|BEARISH\|CALL WRITING\|PUT BUYING\|PUT SHORT COVERING\|STOP\|−₹[0-9,]*\)/${R}\1${N}/g" \
    -e "s/\(NEUTRAL\|EXIT\|HALF\|MANUAL\|KITE SL\)/${Y}\1${N}/g" \
    -e "s/^\(   OPEN\)/${B}\1${N}/" \
    -e "s/^\(   [A-Z]* spot [0-9,.]*\)/${B}\1${N}/" \
    -e "s/^\(   levels:\)/${C}\1${N}/" \
    -e "s/\(skipped\|blocked\|failed\|Too many requests\|✗\|⚠️\)/${M}\1${N}/g"
}
TR="BUY|EXIT|STOP|HALF|LOT 1|MANUAL|KITE SL|   OPEN|failed|✗|=====|📋"
# keep one index: a line naming an index sets it; lines that name none (alert details) follow the last one
AWK=(awk); awk -W version 2>&1 | grep -q mawk && AWK=(awk -W interactive)   # mawk: line by line for tail -f
only() {
  if [ -z "$IDX" ]; then cat; return; fi
  "${AWK[@]}" -v w="$IDX" '{ if ($0 ~ /BANKNIFTY/) c = "BANKNIFTY"; else if ($0 ~ /SENSEX/) c = "SENSEX";
                     else if ($0 ~ /NIFTY/) c = "NIFTY"; else if ($0 ~ /^===== /) c = w }
                   c == w || c == "" { print; fflush() }'
}
pick() { if [ "$1" = trades ]; then grep -E "$TR"; else cat; fi; }
# split the log into trading days: a new day starts when the clock goes back (15:25 → 09:16); holiday
# "market closed" lines are left out
sessions() {
  grep -v "market closed today" "$LOG" | awk -v want="$1" '
    BEGIN { n = 0 }
    match($0, /^\[[0-9][0-9]:[0-9][0-9]\]/) { t = substr($0, 2, 5); if (prev != "" && t < prev && prev >= "12:00" && t < "12:00") n++; prev = t }
    /^===== OI trend / { if (NR > 1) n++; prev = "" }
    { day[n] = day[n] $0 "\n" }
    END { k = n - want + 1; if (k < 0) k = 0; printf "%s", day[k] }'
}
case "$1" in
  day) [ -z "$2" ] && { echo "usage: bash scripts/oilog.sh day YYYY-MM-DD"; exit 1; }
       awk -v d="$2" '/^===== OI trend /{on = index($0, d) > 0} on' "$LOG" | only | pick "$3" | colour
       grep -q "===== OI trend $2" "$LOG" || echo "no marker for $2 in $LOG — try: bash scripts/oilog.sh back 1" ;;
  back) n="${2:-1}"
        sessions "$n" | only | pick "$3" | colour ;;
  trades) tail -n 4000 "$LOG" | only | grep -E "$TR" | colour ;;
  *) tail -n "${1:-40}" -f "$LOG" | only | colour ;;
esac
