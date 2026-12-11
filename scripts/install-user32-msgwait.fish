#!/usr/bin/env fish

# Apply (or re-verify) the user32 MsgWait stop-latency hook inside a
# GE-Proton runner. Idempotent: an already-patched DLL is only verified.
# See patch-user32-msgwait.py for the hook itself.

function fail
    echo "ERROR: $argv" >&2
    return 1
end

function main
    if test (count $argv) -ne 1
        echo "Usage: install-user32-msgwait.fish GE_PROTON_ROOT" >&2
        return 64
    end

    set -l script_dir (dirname (realpath (status --current-filename)))
    set -l patcher "$script_dir/patch-user32-msgwait.py"
    set -l ge_root "$argv[1]"
    set -l dll_dst "$ge_root/files/lib/wine/x86_64-windows/user32.dll"

    test -f "$patcher"
    or begin
        fail "missing patcher: $patcher"
        return 66
    end

    test -f "$dll_dst"
    or begin
        fail "missing destination DLL: $dll_dst"
        return 66
    end

    python3 "$patcher" --dll "$dll_dst"
    or begin
        fail "failed to apply the user32 MsgWait hook: $dll_dst"
        return 1
    end

    python3 "$patcher" --dll "$dll_dst" --check
    or begin
        fail "user32 MsgWait hook verification failed: $dll_dst"
        return 1
    end

    echo
    echo "SHA-256:"
    sha256sum -- "$dll_dst"
    or return 1

    return 0
end

main $argv
exit $status
