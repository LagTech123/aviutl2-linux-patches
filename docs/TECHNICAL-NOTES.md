# Technical Notes

Last updated: 2026-12-10

## DXVK: D3D11 format 69

AviUtl2 queries the following format through `ID3D11Device::CheckFormatSupport()`:

```text
DXGI_FORMAT_G8R8_G8B8_UNORM
format ID: 69
```

On systems where the corresponding Vulkan format resolves to `VK_FORMAT_UNDEFINED` in DXVK, AviUtl2 could not continue its startup.

The patch is designed to apply only under all of these conditions:

- The executable name is `aviutl2.exe`
- The queried format is 69
- The Vulkan mapping is `VK_FORMAT_UNDEFINED`

When a valid Vulkan mapping exists, or in other applications, normal processing is preserved.

Patch:

```text
patches/dxvk/0001-aviutl2-format-support.patch
```

Note:

The original environment confirmed the behaviour of the modified `d3d11.dll`, but on a separate environment on 2026-07-31 the distributed patch did not apply to a clean source tree.
The implementation intent of the patch and the reproducibility of the patch file are evaluated separately.

## Wine DirectWrite

AviUtl2's text operations require the following methods:

```text
IDWriteTextLayout::HitTestTextRange()
IDWriteTextLayout::HitTestPoint()
IDWriteTextLayout::HitTestTextPosition()
```

### `HitTestTextRange()`

Called when drawing the text selection range.
AviUtl2 could not continue processing when Wine returned `E_NOTIMPL`.

### `HitTestPoint()`

Used to convert coordinates to character positions when entering edit mode.
The original Wine implementation returned `E_NOTIMPL`.

The final implementation reuses the existing `HitTestTextPosition()` and selects an appropriate position from the text metrics and distances.

### Failure positions of `HitTestTextPosition()`

When `E_FAIL` is returned at certain positions, unconditionally accepting that position stops AviUtl2's processing.
The additional stabilization skips failing positions.

Patch:

```text
patches/wine/0001-implement-dwrite-hit-testing.patch
```

## Wine d2d1: DrawTextLayout CLIP

AviUtl2's timeline draws labels such as object names with `ID2D1RenderTarget::DrawTextLayout()`. In that case `D2D1_DRAW_TEXT_OPTIONS_CLIP` (0x2) is specified, but Wine's d2d1 ignored this option:

```text
fixme:d2d1:Ignoring options 0x2.
```

As a result, labels wider than the layout were drawn outside the object rectangle. On Windows the CLIP option clips them to the layout metrics.

The implementation builds a clip rectangle from the `layoutWidth` / `layoutHeight` of `IDWriteTextLayout::GetMetrics()` and the drawing origin, and wraps glyph drawing in `PushAxisAlignedClip()` / `PopAxisAlignedClip()`. Because it reuses the existing scissor clip stack, no additional GPU state is needed.

Patch:

```text
patches/wine/0004-implement-d2d1-draw-text-clip.patch
```

## Preview playback stop latency (fixed)

### Symptom

Stopping during preview playback was limited by the input-processing period of the playback loop, not by `BufferTime`. Measurements showed about 0.6-0.9 s from the stop request (`PostMessage WM_KEYDOWN VK_SPACE`) until audio stopped, with no difference depending on whether video objects were present. Changing `[Player] BufferTime` to 100 / 500 / 1500 changed neither the PipeWire stream buffer attributes (`pulse.attr.tlength` etc.) nor the stop latency. The earlier claim of "20 ms stop with BufferTime=100" could not be reproduced and was a mismeasurement.

During playback AviUtl2 did not process mouse input at all (clicks in menus, timeline, and preview were all dead). The keyboard was only picked up when a key was held down, at roughly 0.6 s intervals. Once the stop action was actually processed, playback stopped immediately - so the latency was purely waiting for input to be picked up by the playback loop.

Unlike Windows, a spinning/busy cursor also stayed next to the pointer during playback.

### Root cause

The playback loop calls `user32!MsgWaitForMultipleObjects()` at `aviutl2.exe+0x14029d78c`:

```text
MsgWaitForMultipleObjects(count, handle_array, INFINITE, 0x1cff)
handle_array = [frame-event, ..., message-queue]
```

- The message-queue handle is appended last, so it has index `count`.
- The application only pumps messages when the return value equals `count` (queue signalled). `ret < count` means an object handle won and the corresponding frame handler runs; `ret >= count` (timeout/failure) just loops.
- Wine's wait returns the lowest-numbered signalled handle when several are signalled. The playback frame event is essentially always signalled, so it always wins the tie and the queue never wins.
- Consequence: queued space/click input sits unpumped for 0.6-0.9 s, and `WM_SETCURSOR` is never re-dispatched, which is why the busy cursor never disappears during playback.

`QS_ALLINPUT` in this Wine build is `0x1cff`, identical to the wake mask the application passes.

### Fix

A binary hook in GE-Proton's PE `user32.dll`. The export wrapper for `MsgWaitForMultipleObjects` (RVA `0x42910`) is only `0x25` bytes, so its first instruction becomes a `jmp rel32` to a code cave at RVA `0x95b70` - zero padding at the end of `.text`, inside the page-rounded mapping of `VirtualSize` (1168 bytes available, verified against Wine's image mapper).

The cave:

1. Reproduces the original wrapper: calls `win32u!NtUserMsgWaitForMultipleObjectsEx(count, handles, timeout, mask, flags = bWaitAll)` through user32's own IAT slot (`0xd91a0`).
2. Returns the result unchanged when `ret >= count` (queue, timeout, or failure).
3. Returns unchanged when the wake mask does not intersect `QS_ALLINPUT` (`0x1cff`).
4. Checks the process: reads `TEB -> PEB -> ProcessParameters -> ImagePathName` (`gs:[0x30]`, `+0x60`, `+0x20`; length at `+0x60`, buffer at `+0x68`) and compares the last 11 UTF-16 characters case-insensitively against `aviutl2.exe`. Any other process is unaffected.
5. Calls `win32u!NtUserGetQueueStatus(0x1cff)` through user32's IAT (`0xd9048`); the current wake bits are the HIWORD of the result. If input is pending, it returns `count` so the application pumps messages immediately.

The cave uses only volatile registers, so its `rbp` frame matches the `UNWIND_INFO` it ships (push rbp / set-fpreg / alloc-small - no `SAVE_NONVOL` codes required). A `RUNTIME_FUNCTION` for the cave is appended to `.pdata` and the exception data directory grows by 12 bytes, keeping exception unwinding correct.

Apply or revert:

```bash
python3 scripts/patch-user32-msgwait.py           # apply (backs up to user32.dll.stock)
python3 scripts/patch-user32-msgwait.py --revert  # restore the stock DLL
python3 scripts/patch-user32-msgwait.py --check   # verify; exit 0 iff patched
```

`scripts/install-user32-msgwait.fish <GE_PROTON_ROOT>` wraps apply + verify for a whole runner, and the interactive setup calls it automatically in the `full`, `artifacts`, and `deploy` modes; `validate` fails when the hook is missing. This is how every runner produced by this repository gets the fix.

The script sanity-checks the hook-site bytes, the zero-filled cave region, and the `.pdata` slack before writing anything, so it fails cleanly instead of corrupting a DLL from a different GE-Proton build. All RVAs above are specific to the GE-Proton 11-1 wine-11.0 build and must be re-derived for any other build.

### Why win32u was not patched directly

An earlier attempt widened the equivalent check in Wine's `win32u` source (`NtUserMsgWaitForMultipleObjectsEx`: report the queue wake when input is pending, scoped to `aviutl2.exe`) and swapped the locally built `win32u.so` into the runner. The application then refused to start:

```text
__wine_set_user_driver version mismatch, driver wants 109 but win32u has 108
NtUserRegisterClassExWOW Failed to get shared session object for window class
get_desktop_window failed to create desktop window
```

The local Wine 11.0 tree (driver API 108) and GE-Proton's wine-11.0 Staging/Proton build (driver API 109) have incompatible unix-side ABIs: the driver vtable version (`WINE_GDI_DRIVER_VERSION`) and shared session object layouts do not match. Unix libraries must never be mixed between the two trees - only the PE layer is safe to modify. PE syscall stubs are pure passthroughs and their syscall IDs match between the builds (e.g. `NtUserMsgWaitForMultipleObjectsEx` = `0x14bb`, `NtUserGetQueueStatus` = `0x143b`), which is what makes the PE-level hook safe.

## IME triage

Paths compared:

- Fcitx5/Mozc + Wine XIM
- `XMODIFIERS=@im=none`
- XIM `overthespot`
- Wine native Wayland

Disabling XIM changed the symptoms, so the IME initially looked like the cause.
However, both X11 and native Wayland reached the unimplemented DirectWrite path.

Conclusion from the original environment:

```text
Root cause: unimplemented hit-testing in Wine DirectWrite
IME: exposed the crash path but was not the root cause
```

## L-SMASH Works / NVDEC

Frames returned by FFmpeg's `av1_cuvid` are GPU-side hardware frames.
The existing L-SMASH Works output path assumed ordinary frames that could be referenced directly from the CPU.

It therefore transfers them to CPU-side frames before output using:

```c
av_hwframe_transfer_data()
```

Patch:

```text
patches/l-smash-works/0001-transfer-hardware-frames-before-output.patch
```

Settings:

```ini
libavsmash_disabled=1
libav_disabled=0
preferred_decoders=av1_cuvid
```

## DLL override

Values from the original environment:

```text
nvcuda,nvcuvid,nvencodeapi64=n;d3d11,dxgi,d3d10core=n,b;d3dcompiler_47=n,b;dwrite=b
```

Meaning:

- NVIDIA CUDA / NVDEC / NVENC DLLs are native
- DXVK's D3D DLLs are native-first with builtin fallback
- `dwrite` uses the patched builtin

## Non-portable layout

AviUtl2 itself:

```text
C:\AviUtl2
```

Plugins and settings:

```text
C:\ProgramData\aviutl2
```

The `data` directory inside the application directory is not used.
This separation keeps updating the application ZIP independent of plugin management.

## Reproducibility issues

At this point, the following three items are not fully automated:

1. CI verification that the DXVK patch reliably applies to a clean DXVK 2.7.1
2. Installation of MinGW Vulkan-Headers
3. Building the full set of MinGW static dependencies for L-SMASH Works

Until these are resolved, operation verification in the original environment and reproduction verification in a clean environment must be treated as separate claims.
