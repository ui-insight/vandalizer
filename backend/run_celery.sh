#!/bin/bash
# Celery worker management for vandalizer-next.
#
# Usage:
#   ./run_celery.sh start    — Start all workers and beat
#   ./run_celery.sh stop     — Stop all workers
#   ./run_celery.sh status   — Check status
#   ./run_celery.sh logs     — Tail all logs
#   ./run_celery.sh logs <queue>  — Tail logs for a specific queue

set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

LOG_DIR="$SCRIPT_DIR/logs/celery"
PID_DIR="$SCRIPT_DIR/pids"
mkdir -p "$LOG_DIR" "$PID_DIR"

CELERY_APP="celery_worker.celery_app"

# Resolve how to invoke celery. In the Docker image the venv bin dir is on
# PATH (see Dockerfile) so `celery` resolves directly; in a local uv-managed
# checkout it is not, so fall back to `uv run celery`. Unquoted expansion of
# $CELERY below splits "uv run celery" into separate words (POSIX-safe; the
# container runs this under `sh`, so no bash arrays).
if command -v celery >/dev/null 2>&1; then
    CELERY="celery"
elif command -v uv >/dev/null 2>&1; then
    CELERY="uv run celery"
else
    echo "Error: 'celery' is not on PATH and 'uv' is unavailable." >&2
    echo "Activate the virtualenv or install uv (https://docs.astral.sh/uv/), then retry." >&2
    exit 1
fi

start_worker() {
    local name="$1"
    local queues="$2"
    local concurrency="$3"

    # Clean stale PID files from previous container runs
    rm -f "$PID_DIR/$name.pid"

    echo "Starting worker: $name (queues=$queues, concurrency=$concurrency)"
    $CELERY -A "$CELERY_APP" worker \
        --queues="$queues" \
        --concurrency="$concurrency" \
        --hostname="$name@%h" \
        --loglevel=info \
        --logfile="$LOG_DIR/$name.log" \
        --pidfile="$PID_DIR/$name.pid" \
        --detach
}

case "${1:-help}" in
    start)
        echo "Starting Celery workers for vandalizer-next..."

        # Clean all stale PID files (handles container restarts)
        rm -f "$PID_DIR"/*.pid

        start_worker "documents" "documents" 8
        start_worker "workflows" "workflows" 6
        start_worker "uploads"   "uploads"   4
        start_worker "passive"   "passive"   2
        start_worker "sourcing"  "sourcing"  2
        start_worker "default"   "default"   2

        echo "Starting Celery Beat..."
        rm -f "$PID_DIR/beat.pid"
        $CELERY -A "$CELERY_APP" beat \
            --loglevel=info \
            --logfile="$LOG_DIR/beat.log" \
            --pidfile="$PID_DIR/beat.pid" \
            --detach

        echo "All workers started."

        # In a container, keep the script alive so the container doesn't exit.
        # Detached workers run as child processes — wait for any to exit.
        # Detect a real container. `/.dockerenv` is Docker-specific and
        # `/run/.containerenv` is podman's equivalent; the cgroup check greps
        # for container runtime markers because /proc/1/cgroup exists on every
        # Linux host (a bare `-f` test would falsely trigger on local Linux
        # dev machines and hang the script in the stay-alive loop below).
        if [ -f /.dockerenv ] || [ -f /run/.containerenv ] \
            || grep -qaE 'docker|containerd|kubepods|libpod' /proc/1/cgroup 2>/dev/null; then
            echo "Running in container — staying alive to keep container running."
            # This shell is PID 1, which ignores SIGTERM unless it traps it:
            # without this, `docker stop` waits out its grace period and then
            # SIGKILLs everything (exit 137), killing in-flight tasks mid-run.
            # Pass the stop on to the detached workers (a warm shutdown) and
            # give them until just inside compose's stop_grace_period.
            shutdown() {
                echo "Stop requested — shutting workers down."
                for pidfile in "$PID_DIR"/*.pid; do
                    [ -f "$pidfile" ] || continue
                    kill -TERM "$(cat "$pidfile")" 2>/dev/null || true
                done
                waited=0
                while [ "$waited" -lt 50 ]; do
                    alive=false
                    for pidfile in "$PID_DIR"/*.pid; do
                        [ -f "$pidfile" ] || continue
                        kill -0 "$(cat "$pidfile")" 2>/dev/null && alive=true
                    done
                    [ "$alive" = false ] && break
                    sleep 1
                    waited=$((waited + 1))
                done
                exit 0
            }
            trap shutdown TERM INT
            # Wait forever, monitoring worker health
            while true; do
                # Backgrounded so the trap runs at once, not after the sleep.
                sleep 30 &
                wait $!
                # Check if at least one worker is still running
                alive=false
                for pidfile in "$PID_DIR"/*.pid; do
                    [ -f "$pidfile" ] || continue
                    pid=$(cat "$pidfile")
                    if kill -0 "$pid" 2>/dev/null; then
                        alive=true
                        break
                    fi
                done
                if [ "$alive" = false ]; then
                    echo "All workers have exited — restarting."
                    exec "$0" start
                fi
            done
        fi
        ;;

    stop)
        echo "Stopping all Celery workers..."
        for pidfile in "$PID_DIR"/*.pid; do
            [ -f "$pidfile" ] || continue
            pid=$(cat "$pidfile")
            name=$(basename "$pidfile" .pid)
            if kill -0 "$pid" 2>/dev/null; then
                echo "  Stopping $name (PID $pid)..."
                kill "$pid"
            else
                echo "  $name already stopped"
            fi
            rm -f "$pidfile"
        done
        echo "Done."
        ;;

    status)
        echo "Celery worker status:"
        for pidfile in "$PID_DIR"/*.pid; do
            [ -f "$pidfile" ] || continue
            pid=$(cat "$pidfile")
            name=$(basename "$pidfile" .pid)
            if kill -0 "$pid" 2>/dev/null; then
                echo "  ✓ $name (PID $pid) running"
            else
                echo "  ✗ $name (PID $pid) not running"
                rm -f "$pidfile"
            fi
        done
        [ ! "$(ls -A "$PID_DIR" 2>/dev/null)" ] && echo "  No workers running"
        ;;

    logs)
        queue="${2:-}"
        if [ -n "$queue" ]; then
            tail -f "$LOG_DIR/$queue.log"
        else
            tail -f "$LOG_DIR"/*.log
        fi
        ;;

    *)
        echo "Usage: $0 {start|stop|status|logs [queue]}"
        exit 1
        ;;
esac
