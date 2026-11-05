#!/usr/bin/env bash

SHARED_CACHE_LEASE_FD=
SHARED_CACHE_BIND_ARGS=()
SHARED_CACHE_NAMESPACE_ARGS=()

start_shared_caches() {
    local key manager directory lock_fd namespace_pid destination attempt
    key="$(printf '%s' "$CACHE_OVERLAY_HOME" | sha256sum)"
    key="${key:0:16}"
    manager="$CACHE_OVERLAY_HOME/.manager"
    local unit="copilot-cache-$key.service"

    if [[ -L "$manager" || (-e "$manager" && ! -d "$manager") ]]; then
        echo "error: invalid shared cache manager directory: $manager" >&2
        return 1
    fi
    mkdir -p "$manager"
    if [[ "$(stat -c %u "$manager")" != "$USER_ID" ]]; then
        echo "error: shared cache manager directory is not owned by the current user" >&2
        return 1
    fi
    chmod 700 "$manager"
    for directory in lock leases namespace.pid mounted version; do
        if [[ -L "$manager/$directory" ||
            (-e "$manager/$directory" && ! -f "$manager/$directory") ]]; then
            echo "error: invalid shared cache manager file: $manager/$directory" >&2
            return 1
        fi
    done

    exec {lock_fd}>>"$manager/lock"
    flock -x "$lock_fd"
    exec {SHARED_CACHE_LEASE_FD}>>"$manager/leases"
    local other_clients=false running=false
    if ! flock -xn "$SHARED_CACHE_LEASE_FD"; then
        other_clients=true
    fi
    if [[ -s "$manager/namespace.pid" && -f "$manager/version" &&
        "$(<"$manager/version")" == 2 ]] &&
        systemd_user is-active --quiet "$unit"; then
        namespace_pid="$(<"$manager/namespace.pid")"
        if [[ "$namespace_pid" =~ ^[1-9][0-9]*$ &&
            -d "/proc/$namespace_pid/root" ]]; then
            running=true
        fi
    fi
    if [[ "$running" != true && "$other_clients" == true ]]; then
        echo "error: shared cache keeper stopped while sessions still hold its mounts; close those sessions before restarting" >&2
        flock -u "$lock_fd"
        exec {lock_fd}>&-
        return 1
    fi
    flock -s "$SHARED_CACHE_LEASE_FD"

    if [[ "$running" != true ]]; then
        # Also wait for a previous keeper's systemd unit to finish stopping.
        if ! systemd_user stop "$unit" >/dev/null 2>&1 &&
            [[ "$(systemd_user show --property=LoadState --value "$unit" 2>/dev/null)" != not-found ]]; then
            echo "error: could not stop the previous shared cache keeper: $unit" >&2
            flock -u "$lock_fd"
            exec {lock_fd}>&-
            return 1
        fi
        rm -f -- "$manager/namespace.pid" "$manager/mounted" "$manager/version"
        if ! systemd_run_user --unit="$unit" --collect --quiet \
            --property=Type=exec --property=TimeoutStopSec=15 \
            --property=StandardOutput=journal --property=StandardError=journal \
            -- /usr/bin/python3 "$SCRIPT_DIR/cache/service.py" \
            "$manager" "$BWRAP_BIN" "${SHARED_CACHE_OVERLAY_ARGS[@]}"; then
            flock -u "$lock_fd"
            exec {lock_fd}>&-
            return 1
        fi
    fi

    local ready=false
    for ((attempt = 0; attempt < 300; attempt++)); do
        if [[ -s "$manager/namespace.pid" ]]; then
            namespace_pid="$(<"$manager/namespace.pid")"
            if [[ "$namespace_pid" =~ ^[1-9][0-9]*$ &&
                -d "/proc/$namespace_pid/root" ]]; then
                ready=true
                break
            fi
        fi
        if ! systemd_user is-active --quiet "$unit"; then
            break
        fi
        sleep 0.1
    done
    if [[ "$ready" != true ]]; then
        echo "error: shared cache mounts failed to start; inspect journalctl --user -u $unit" >&2
        flock -u "$lock_fd"
        exec {lock_fd}>&-
        return 1
    fi

    SHARED_CACHE_BIND_ARGS=()
    for destination in "${SHARED_CACHE_DESTINATIONS[@]}"; do
        SHARED_CACHE_BIND_ARGS+=(
            --bind "$destination" "$destination"
        )
    done
    # Resolve bind sources inside the keeper's root, not the host's lower dirs.
    # shellcheck disable=SC2034
    SHARED_CACHE_NAMESPACE_ARGS=(
        /usr/bin/nsenter --target "$namespace_pid" --user --mount
        --preserve-credentials --root "--wdns=$WORKDIR" --
    )
    flock -u "$lock_fd"
    exec {lock_fd}>&-
}

cleanup_shared_caches() {
    if [[ -n "$SHARED_CACHE_LEASE_FD" ]]; then
        # Close, rather than unlock: surviving sandbox processes also hold it.
        exec {SHARED_CACHE_LEASE_FD}>&-
        SHARED_CACHE_LEASE_FD=
    fi
}
