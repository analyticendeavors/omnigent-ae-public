#!/usr/bin/env bash
# Put the counting wrapper (gh.sh beside this file) in front of gh for this user, or take it out
# again. No sudo; the real gh is never moved, changed or run. Added 2026-12-23.
#
#   deploy/gh-count/install.sh            # what deploy/install-host.sh runs; safe to repeat
#   deploy/gh-count/install.sh --remove   # the way back; later deploys leave it out
#   deploy/gh-count/install.sh --on       # after --remove: put it in again
#
# The wrapper goes where the host's chats look first (the PATH in
# deploy/systemd/ae-omnigent-host.service). When a link to gh is there, the wrapper takes its
# place and the link's target is kept for the way back. When the program itself is first, the
# wrapper goes in a folder of this user that comes before it. When there is none, nothing is
# installed. Before it goes in, the wrapper has to pass a try with a stand-in for gh.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEEP="${AE_GH_COUNT_HOME:-$HOME/.local/share/ae-gh-count}"
CALLS="${AE_AUTO_UPDATE_STATE:-$HOME/.omnigent-ae-auto-update}/gh-calls"
LOOK="${AE_GH_COUNT_PATH:-$HOME/.omnigent-host/venv/bin:$HOME/.local/node/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin}"

note() { printf 'gh count: %s\n' "$*" >&2; }
die() { note "error: $*"; exit 1; }
# Whether $1 is the wrapper, also behind a link; ours: the file itself is.
wrapper() { [ -f "$1" ] && [ "$(sed -n '2{s/^\(# ae-gh-count\).*/\1/p;q}' "$1" 2>/dev/null)" = "# ae-gh-count" ]; }
ours() { [ ! -L "$1" ] && wrapper "$1"; }

# keep NAME VALUE: a file for the way back, moved over the old one, so that an install broken off
# at any point leaves one that can be read.
keep() {
  printf '%s\n' "$2" >"$KEEP/$1.new"
  mv -fT "$KEEP/$1.new" "$KEEP/$1"
}

# render REAL CALLS: the wrapper with its two paths, on stdout.
render() {
  local path
  for path in "$@"; do
    # They go between single quotes and through sed: plain absolute paths only.
    [[ "$path" =~ ^/[A-Za-z0-9_./+@-]+$ ]] || die "cannot use the path $path (letters, digits and _./+@- only)"
  done
  sed -e "s#__AE_GH_REAL__#$1#" -e "s#__AE_GH_CALLS__#$2#" "$HERE/gh.sh"
}

# Put back what the wrapper replaced; what is kept for that goes last.
take_out() {
  local place="" link=""
  # One that is there and cannot be read ends this: nothing kept is deleted unread.
  [ ! -e "$KEEP/place" ] || place="$(cat "$KEEP/place")"
  if [ -n "$place" ] && ours "$place"; then
    [ ! -e "$KEEP/link" ] || link="$(cat "$KEEP/link")"
    if [ -n "$link" ]; then
      rm -f "$place.ae-old"
      ln -s "$link" "$place.ae-old"
      mv -fT "$place.ae-old" "$place"
      note "removed; $place is the link to $link again"
    else
      rm -f "$place"
      note "removed $place"
    fi
  else
    note "nothing to remove${place:+: $place is not the wrapper any more, so it stays as it is}"
  fi
  [ -z "$place" ] || rm -f "${place:?}.ae-old" "${place:?}.ae-new"
  rm -f "${KEEP:?}"/{place,link,real}{,.new}
}

remove() {
  take_out
  rm -rf "${KEEP:?}"/try.*
  rm -f "$CALLS"/[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]
}

case "${1:-}" in
  --remove)
    remove
    mkdir -p "$KEEP"
    : >"$KEEP/off"
    exit 0
    ;;
  --on) rm -f "$KEEP/off" ;;
  "") ;;
  *) die "usage: $0 [--remove | --on]" ;;
esac
if [ -e "$KEEP/off" ]; then
  note "left out, as --remove was run here ($0 --on puts it in)"
  exit 0
fi

IFS=: read -r -a folders <<<"$LOOK"
find_first() {
  local folder
  first=""
  for folder in "${folders[@]}"; do
    if [ -f "$folder/gh" ] && [ -x "$folder/gh" ]; then
      first="$folder/gh"
      return
    fi
  done
}
find_first
held=""
[ ! -e "$KEEP/place" ] || held="$(cat "$KEEP/place")"
if [ -n "$held" ] && [ "$held" != "$first" ] && ours "$held"; then
  # Another gh comes first now. One wrapper and one way back at a time: the old one goes out.
  take_out
  find_first
fi
[ -n "$first" ] || { note "gh is not installed, so there is nothing to count"; exit 0; }

place="" link="" real="$first"
if ours "$first"; then
  place="$first"
  real="$(cat "$KEEP/real" 2>/dev/null)" || die "$first is the wrapper but $KEEP/real is gone; delete $first, put gh back and run this again"
  [ ! -e "$KEEP/link" ] || link="$(cat "$KEEP/link")"
elif [ -L "$first" ] && [ -w "$(dirname "$first")" ]; then
  place="$first"
  link="$(readlink "$first")"
  case "$link" in /*) real="$link" ;; *) real="$(dirname "$first")/$link" ;; esac
else
  for folder in "${folders[@]}"; do
    [ "$folder" != "$(dirname "$first")" ] || break
    # Never the host's own venv: its next rebuild would not know the file.
    case "$folder" in "$HOME/.omnigent-host/"*) continue ;; esac
    if [ -d "$folder" ] && [ -w "$folder" ] && [ ! -e "$folder/gh" ] && [ ! -L "$folder/gh" ]; then
      place="$folder/gh"
      break
    fi
  done
  [ -n "$place" ] || { note "gh is first at $first and no folder of yours comes before it, so it stays uncounted"; exit 0; }
fi
if [ ! -x "$real" ] || wrapper "$real" || { [ "$real" -ef "$place" ] && [ ! -L "$place" ]; }; then
  die "$real is not a real gh; gh stays as it is"
fi

mkdir -p "$KEEP"
trial="$(mktemp -d "$KEEP/try.XXXXXX")"
trap 'rm -rf "$trial" "$place.ae-new"' EXIT
# The try: a stand-in gh must get its arguments and input, and its exit code must come back.
# shellcheck disable=SC2016  # the stand-in expands these, not this script
printf '#!/bin/sh\nread -r line\nprintf "%%s|" "$#" "$2" "$line"\nexit 7\n' >"$trial/stand-in"
render "$trial/stand-in" "$trial/calls" >"$trial/gh"
chmod 755 "$trial/stand-in" "$trial/gh"
rc=0
said="$(echo typed | env -u AE_GH_COUNT "$trial/gh" pr "a b" 2>&1)" || rc=$?
[ "$rc" = 7 ] && [ "$said" = "2|a b|typed|" ] \
  || die "the wrapper did not pass its try (exit $rc); gh is unchanged"

render "$real" "$CALLS" >"$trial/ready"
chmod 755 "$trial/ready"
mkdir -p "$(dirname "$CALLS")"
[ -d "$CALLS" ] || mkdir -m 700 "$CALLS"
# The way back is written before the wrapper goes in.
keep real "$real"
if [ -n "$link" ]; then keep link "$link"; else rm -f "$KEEP/link"; fi
keep place "$place"
cp "$trial/ready" "$place.ae-new"
mv -fT "$place.ae-new" "$place"
note "$place counts and then runs $real (way back: $0 --remove)"
