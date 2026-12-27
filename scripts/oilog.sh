#!/usr/bin/env bash
# Colour view of the OI trend bot log. Usage:
#   bash scripts/oilog.sh            live (tail -f), last 40 lines first
#   bash scripts/oilog.sh 200        live, last 200 lines first
#   bash scripts/oilog.sh trades     buys, exits, open trades and errors (last 4000 log lines)
cd "$(dirname "$0")/.." || exit 1
LOG=oi_trend.log
G=$'\e[1;32m'; R=$'\e[1;31m'; Y=$'\e[1;33m'; C=$'\e[36m'; M=$'\e[1;35m'; B=$'\e[1;34m'; D=$'\e[2m'; N=$'\e[0m'
colour() {
  sed -u \
    -e "s/^\(\[[0-9:]*\]\)/${D}\1${N}/" \
    -e "s/\(BUY CE\|BULLISH\|PUT WRITING\|CALL BUYING\|CALL SHORT COVERING\|LOT 1\|riding\|+₹[0-9,]*\)/${G}\1${N}/g" \
    -e "s/\(BUY PE\|BEARISH\|CALL WRITING\|PUT BUYING\|PUT SHORT COVERING\|STOP\|−₹[0-9,]*\)/${R}\1${N}/g" \
    -e "s/\(NEUTRAL\|EXIT\|HALF\|MANUAL\|KITE SL\)/${Y}\1${N}/g" \
    -e "s/^\(   OPEN\)/${B}\1${N}/" \
    -e "s/^\(   [A-Z]* spot [0-9,.]*\)/${B}\1${N}/" \
    -e "s/^\(   levels:\)/${C}\1${N}/" \
    -e "s/\(skipped\|blocked\|failed\|Too many requests\|✗\|⚠️\)/${M}\1${N}/g"
}
case "$1" in
  trades) tail -n 4000 "$LOG" | grep -E "BUY|EXIT|STOP|HALF|LOT 1|MANUAL|KITE SL|   OPEN|failed|✗" | colour ;;
  *) tail -n "${1:-40}" -f "$LOG" | colour ;;
esac
