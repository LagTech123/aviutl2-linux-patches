#!/usr/bin/env python3
"""Fix AviUtl2 preview stop latency by hooking user32!MsgWaitForMultipleObjects.

Symptom
-------
During preview playback, pressing space (or clicking anything) took
0.6-0.9 s to take effect, and the cursor stayed on the "busy" shape.
BufferTime and the audio backend were not involved.

Root cause
----------
AviUtl2's playback loop waits with MsgWaitForMultipleObjects() on
[frame-event ..., message-queue] and only pumps messages when the call
returns the queue index (the last handle). Wine returns the lowest-numbered
signalled handle on ties, and the frame event is essentially always
signalled, so the queue never wins: input stays unpumped and WM_SETCURSOR
is never re-evaluated.

Fix
---
Redirect the export to a code cave (see user32-msgwait-cave.S) inside the
same user32.dll that reproduces the original call and then reports the queue
as signalled (ret = count) when

  * the wait was satisfied by an object handle (ret < count),
  * the wake mask intersects QS_ALLINPUT (0x1cff),
  * the process image path ends in "aviutl2.exe" (read from the PEB), and
  * GetQueueStatus(0x1cff) shows pending wake bits.

Only aviutl2.exe is affected; every other process keeps stock behaviour.

This is a binary patch against one specific GE-Proton build. All offsets
below are validated against the file before anything is written, so running
it on a different build fails cleanly instead of corrupting the DLL.

Usage
-----
  python3 patch-user32-msgwait.py            # apply (backs up to *.stock)
  python3 patch-user32-msgwait.py --revert   # restore the stock DLL
  python3 patch-user32-msgwait.py --check    # verify only; exit 0 iff patched
  python3 patch-user32-msgwait.py --dll PATH # patch a specific user32.dll
"""

import argparse
import os
import shutil
import struct
import sys

DEFAULT_DLL = (
    "~/.local/share/Steam/compatibilitytools.d/GE-Proton11-1-aviutl2/"
    "files/lib/wine/x86_64-windows/user32.dll"
)

HOOK_RVA = 0x42910        # export MsgWaitForMultipleObjects
CAVE_RVA = 0x95B70        # zero padding at the end of .text (mapped, exec)
IAT_EX_RVA = 0xD91A0      # IAT slot: win32u!NtUserMsgWaitForMultipleObjectsEx
IAT_GQS_RVA = 0xD9048     # IAT slot: win32u!NtUserGetQueueStatus
ORIG_BYTES = bytes.fromhex("55 48 89 e5 45 85 c0")  # push rbp; mov rbp,rsp; test r8d,r8d

# scripts/user32-msgwait-cave.S assembled with `as --64` + `objcopy -O binary`;
# contains 0x11111111/0x22222222 placeholder rip displacements fixed up below.
CAVE_BIN = bytes.fromhex(
    "554889e54881ec80000000894dd8488955d04c8945c84c894dc08b45308945bc8b4dd8488b55d04c8b45c0448b4dbc8b"
    "45c889442420ff15111111118945b83b45d87377f745bcff1c0000746e65488b042530000000488b4060488b40200fb7"
    "486083f9167254488b50684c8d440aea4c8d0d2222222241ba0b000000410fb7006683f841720a6683f85a77046683c0"
    "2066413b0175244983c0024983c10241ffca75d9b9ff1c0000ff1511111111c1e81085c074058b45d8eb038b45b8c9c3"
    "610076006900750074006c0032002e006500780065009090010008030508f204030150"
)

UNWIND_OFF = 0xD8          # cave offset of the UNWIND_INFO block
TARGET_STR_OFF = 0xC0      # cave offset of the UTF-16 "aviutl2.exe"


def parse_pe(d):
    """Return (coff, opt, data_dir_offset, sections)."""
    e_lfanew = struct.unpack_from("<I", d, 0x3C)[0]
    coff = e_lfanew + 4
    opt_size, = struct.unpack_from("<H", d, coff + 16)
    opt = coff + 20
    magic, = struct.unpack_from("<H", d, opt)
    if magic != 0x20B:
        sys.exit("error: not a PE32+ image (magic 0x%x)" % magic)
    data_dir = opt + 112
    nsec, = struct.unpack_from("<H", d, coff + 2)
    shoff = opt + opt_size
    secs = []
    for i in range(nsec):
        o = shoff + i * 40
        name = d[o:o + 8].split(b"\0")[0].decode()
        vsz, va, rsz, ptr = struct.unpack_from("<IIII", d, o + 8)
        secs.append((name, va, vsz, ptr, rsz))
    return coff, opt, data_dir, secs


def fail(msg):
    sys.exit("error: " + msg)


def build_cave():
    """Return the cave bytes with every rip-relative displacement filled in."""
    cave = bytearray(CAVE_BIN)

    # disp32 at cave offset disp_off; rip = CAVE_RVA + disp_off + 4
    def fixup(disp_off, target_rva):
        struct.pack_into("<i", cave, disp_off, target_rva - (CAVE_RVA + disp_off + 4))

    if cave[0x36:0x3C] != bytes.fromhex("ff 15 11 11 11 11"):
        fail("embedded cave blob does not match user32-msgwait-cave.S")
    fixup(0x38, IAT_EX_RVA)                       # call NtUserMsgWaitForMultipleObjectsEx
    if cave[0x70:0x77] != bytes.fromhex("4c 8d 0d 22 22 22 22"):
        fail("embedded cave blob does not match user32-msgwait-cave.S")
    fixup(0x73, CAVE_RVA + TARGET_STR_OFF)        # lea -> "aviutl2.exe"
    if cave[0xA9:0xAF] != bytes.fromhex("ff 15 11 11 11 11"):
        fail("embedded cave blob does not match user32-msgwait-cave.S")
    fixup(0xAB, IAT_GQS_RVA)                      # call NtUserGetQueueStatus
    return cave


def apply(dll_path):
    with open(dll_path, "rb") as f:
        d = bytearray(f.read())
    _coff, _opt, data_dir, secs = parse_pe(d)

    # --- sanity checks: bail out before touching anything -----------------
    disp, = struct.unpack_from("<i", d, HOOK_RVA + 1)
    if d[HOOK_RVA] == 0xE9 and HOOK_RVA + 5 + disp == CAVE_RVA:
        print("already patched: %s" % dll_path)
        return
    if d[HOOK_RVA:HOOK_RVA + 7] != ORIG_BYTES:
        fail("hook site 0x%x has unexpected bytes %s; this is a different "
             "GE-Proton build (re-derive the offsets first)"
             % (HOOK_RVA, d[HOOK_RVA:HOOK_RVA + 7].hex(" ")))
    cave = build_cave()
    if CAVE_RVA + len(cave) > 0x96000:
        fail("cave does not fit into the .text mapping")
    region = d[CAVE_RVA:CAVE_RVA + len(cave)]
    if any(region):
        fail("cave region at 0x%x is not zero padding" % CAVE_RVA)
    exc_rva, exc_sz = struct.unpack_from("<II", d, data_dir + 3 * 8)
    pdata = [s for s in secs if s[0] == ".pdata"][0]
    if exc_rva + exc_sz + 12 > pdata[1] + pdata[4]:
        fail("no slack in .pdata for the cave's RUNTIME_FUNCTION")
    if any(d[exc_rva + exc_sz:exc_rva + exc_sz + 12]):
        fail(".pdata tail is not zero padding")

    stock = dll_path + ".stock"
    if not os.path.exists(stock):
        shutil.copy2(dll_path, stock)
        print("backup -> %s" % stock)
    else:
        print("backup already present, not touching it: %s" % stock)

    # --- apply ------------------------------------------------------------
    # cave already carries the fixed-up rip displacements (see build_cave)
    d[CAVE_RVA:CAVE_RVA + len(cave)] = cave
    jmp = HOOK_RVA + 5 - CAVE_RVA
    d[HOOK_RVA:HOOK_RVA + 5] = b"\xe9" + struct.pack("<i", -jmp)

    ui_rva = CAVE_RVA + UNWIND_OFF
    d[exc_rva + exc_sz:exc_rva + exc_sz + 12] = struct.pack(
        "<III", CAVE_RVA, CAVE_RVA + len(cave), ui_rva)
    struct.pack_into("<I", d, data_dir + 3 * 8 + 4, exc_sz + 12)

    # --- verify the image before writing ----------------------------------
    disp, = struct.unpack_from("<i", d, HOOK_RVA + 1)
    assert d[HOOK_RVA] == 0xE9 and HOOK_RVA + 5 + disp == CAVE_RVA
    assert cave[0x77:0x7D] == bytes.fromhex("41 ba 0b 00 00 00")  # mov $11,%r10d
    assert cave[0xBF] == 0xC3                                       # ret
    assert cave[TARGET_STR_OFF:TARGET_STR_OFF + 22] == "aviutl2.exe".encode("utf-16-le")
    assert cave[UNWIND_OFF:UNWIND_OFF + 11] == bytes([1, 0, 8, 3, 5, 0x08, 0xF2, 0x04, 0x03, 0x01, 0x50])

    try:
        with open(dll_path, "wb") as f:
            f.write(d)
    except PermissionError:
        os.chmod(dll_path, 0o644)
        with open(dll_path, "wb") as f:
            f.write(d)

    print("patched %s" % dll_path)
    print("  hook   0x%x: jmp -> cave 0x%x (%d bytes)" % (HOOK_RVA, CAVE_RVA, len(cave)))
    print("  pdata  RUNTIME_FUNCTION 0x%x-0x%x, unwind 0x%x (dir 0x%x -> 0x%x)"
          % (CAVE_RVA, CAVE_RVA + len(cave), ui_rva, exc_sz, exc_sz + 12))


def revert(dll_path):
    stock = dll_path + ".stock"
    if not os.path.exists(stock):
        fail("no backup found at %s" % stock)
    shutil.copy2(stock, dll_path)
    print("restored %s from %s" % (dll_path, stock))


def check(dll_path):
    """Exit 0 iff the DLL carries the expected hook; print a reason otherwise."""
    with open(dll_path, "rb") as f:
        d = f.read()
    cave = build_cave()
    problems = []

    if len(d) < HOOK_RVA + 5 or d[HOOK_RVA] != 0xE9:
        problems.append("hook site 0x%x is not a jmp" % HOOK_RVA)
    else:
        disp, = struct.unpack_from("<i", d, HOOK_RVA + 1)
        if HOOK_RVA + 5 + disp != CAVE_RVA:
            problems.append("hook jumps to 0x%x instead of cave 0x%x"
                            % (HOOK_RVA + 5 + disp, CAVE_RVA))

    if len(d) < CAVE_RVA + len(cave):
        problems.append("file is too small to contain the cave at 0x%x" % CAVE_RVA)
    elif d[CAVE_RVA:CAVE_RVA + len(cave)] != cave:
        problems.append("cave bytes at 0x%x do not match the expected hook code"
                        % CAVE_RVA)

    try:
        _coff, _opt, data_dir, _secs = parse_pe(d)
        exc_rva, exc_sz = struct.unpack_from("<II", d, data_dir + 3 * 8)
        want = (CAVE_RVA, CAVE_RVA + len(cave), CAVE_RVA + UNWIND_OFF)
        entries = {struct.unpack_from("<III", d, exc_rva + i * 12)
                   for i in range(exc_sz // 12)}
        if want not in entries:
            problems.append("no RUNTIME_FUNCTION for the cave in .pdata")
    except Exception as exc:                     # not a PE32+ image at all
        problems.append("cannot read the PE exception directory (%s)" % exc)

    if problems:
        for p in problems:
            print("not patched: %s" % p, file=sys.stderr)
        return 1

    print("user32 MsgWait stop-latency hook is present: %s" % dll_path)
    print("  hook 0x%x -> cave 0x%x (%d bytes), unwind 0x%x"
          % (HOOK_RVA, CAVE_RVA, len(cave), CAVE_RVA + UNWIND_OFF))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dll", default=os.path.expanduser(DEFAULT_DLL),
                    help="path to user32.dll (default: GE-Proton AviUtl2 runner)")
    ap.add_argument("--revert", action="store_true", help="restore the stock DLL")
    ap.add_argument("--check", action="store_true",
                    help="verify the hook is present; exit 0 iff patched")
    args = ap.parse_args()

    if not os.path.isfile(args.dll):
        fail("file not found: %s" % args.dll)
    if args.check:
        sys.exit(check(args.dll))
    if args.revert:
        revert(args.dll)
    else:
        apply(args.dll)


if __name__ == "__main__":
    main()
