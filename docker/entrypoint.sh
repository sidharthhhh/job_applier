#!/usr/bin/env bash
# Container entrypoint.
#   docker run IMAGE --naukri --profile sidharth   -> python main.py --naukri --profile sidharth
#   docker run IMAGE python -m personal.naukri.main --status  -> runs the given command as-is
#   (`job-applier` is the installed name of `python main.py` outside Docker; the image runs main.py directly)
#
# Browsers run inside a virtual display (Xvfb) so "visible" mode works headlessly in the
# container (Naukri's bot protection blocks real headless Chromium). Xvfb is managed here
# directly instead of via xvfb-run, which hangs when it runs as PID 1 without --init.
set -Eeuo pipefail

if [[ $# -eq 0 || "$1" == -* ]]; then
  set -- python -u main.py "$@"
fi

if [[ "${USE_XVFB:-true}" != "true" ]] || ! command -v Xvfb >/dev/null 2>&1 || [[ -n "${DISPLAY:-}" ]]; then
  exec "$@"
fi

display_num="${XVFB_DISPLAY:-99}"
export DISPLAY=":${display_num}"
Xvfb "${DISPLAY}" -screen 0 "${XVFB_SCREEN:-1920x1080x24}" -nolisten tcp >/dev/null 2>&1 &
xvfb_pid=$!

# Wait (max ~10s) until the X server accepts connections
for _ in $(seq 1 50); do
  if [[ -e "/tmp/.X11-unix/X${display_num}" ]] || xdpyinfo -display "${DISPLAY}" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "${xvfb_pid}" 2>/dev/null; then
    echo "[entrypoint] Xvfb failed to start; continuing without a virtual display" >&2
    unset DISPLAY
    exec "$@"
  fi
  sleep 0.2
done

# shellcheck disable=SC2329  # invoked via trap EXIT
cleanup() { kill "${xvfb_pid}" 2>/dev/null || true; }
trap cleanup EXIT

# Run the app as a child so this script can forward stop signals and stop Xvfb afterwards
"$@" &
app_pid=$!
trap 'kill -TERM "${app_pid}" 2>/dev/null' TERM INT
set +e
wait "${app_pid}"
status=$?
# A forwarded signal interrupts the first wait; wait again for the real exit status
if kill -0 "${app_pid}" 2>/dev/null; then
  wait "${app_pid}"
  status=$?
fi
exit "${status}"
