# AviUtl2 Linux Patches

Compatibility patches, build scripts, diagnostics, and an interactive setup for running AviUtl2 2.1.3 on x86_64 Linux.

Main stack:

```text
AviUtl2 2.1.3
  + GE-Proton 11-1 / wine-staging 11.0
  + patched DXVK 2.7.1
  + patched Wine DirectWrite
  + user32 MsgWait hook (stop-latency fix)
  + custom L-SMASH Works r1284
  + Fcitx5 / Mozc
  + official AviUtl2 Catalog
```

AviUtl2 itself and third-party plugins are never redistributed. The setup fetches the official distribution and builds/deploys the required compatibility layers locally.

## Current status

Verified on real hardware in two environments.

### CachyOS + NVIDIA GPU (GE-Proton 11-1)

- AviUtl2 2.1.3 launches
- DXVK `DXGI_FORMAT_G8R8_G8B8_UNORM` (format 69) query is avoided
- Japanese UI renders correctly
- Japanese input, conversion, and confirmation via Fcitx5 / Mozc
- Re-entry into the same text object
- Multiple caret movements in a second editing session
- A second round of Japanese input, conversion, and confirmation
- Continued operation after "Trust this plugin"
- AV1 input, playback, and seeking via L-SMASH Works
- NVIDIA NVDEC and hardware frame transfer
- Launching the official AviUtl2 Catalog and installing plugins
- Launch from the Lutris Linux Runner via a fixed wrapper
- Preview playback stops instantly on space, and mouse clicks work during playback (user32 MsgWait hook)

When diagnostics pass, a `GUI-VERIFIED` marker is generated that includes the SHA-256 of the patched DWrite used and of the diagnostic log. First-time input alone does not pass; verification continues through re-editing the same text object a second time.

### Fedora 45 + Intel GPU (GE-Proton 11-1)

Verified on an Acer laptop with an Intel Meteor Lake-P GPU (Mesa ANV, kernel 7.2.11), Fedora Linux 45, KDE Plasma on Wayland, and the AviUtl2-specific GE-Proton 11-1 runner:

- AviUtl2 2.1.3 launches with all patches of this repository applied (DXVK, DirectWrite, d2d1, user32 hook)
- Preview playback of real projects runs at full frame rate without black bars - the Intel readback fix in the DXVK patch took the preview from ~28 fps with black-bar corruption to a clean ~113 fps
- Preview playback stops instantly on space, and mouse clicks are handled during playback (user32 MsgWait hook; verified live with the hook applied)
- Japanese UI renders correctly
- Long timeline labels stay clipped inside the object rectangle (d2d1 CLIP)
- Fcitx5 / Mozc, the official Catalog, NVDEC, and the full `GUI-VERIFIED` diagnostic flow are NVIDIA-environment claims and were not re-run on this machine

## Key fixes

### DXVK

Avoids the launch failure that occurs when AviUtl2 queries format 69 and the corresponding Vulkan format is `VK_FORMAT_UNDEFINED`.

The patch is limited to all of the following conditions:

- The executable is `aviutl2.exe`
- The queried format is 69
- The Vulkan mapping is `VK_FORMAT_UNDEFINED`

The same patch also fixes preview playback on Intel GPUs. Reading back from the coherent (write-combined) staging buffer with a regular `memcpy` costs about 69 ms per frame on Intel ANV, and a cached shadow buffer is not an option on its own because ANV does not make GPU writes to cached memory visible to the CPU (which produced black bars). The patch therefore keeps the coherent memory and gives `aviutl2.exe` a cached shadow buffer filled with SSE4.1 streaming loads (`movntdqa`), which read write-combined memory about 36x faster than `memcpy`. On the real project the preview went from ~28 fps with black bars to a clean ~113 fps on Intel Meteor Lake (Mesa ANV).

### Wine DirectWrite

Implements and stabilizes the hit-testing needed for AviUtl2 text editing:

- `IDWriteTextLayout::HitTestPoint()`
- `IDWriteTextLayout::HitTestTextPosition()`
- `IDWriteTextLayout::HitTestTextRange()`

When no effective run or cluster exists for a character position, it falls back to a synthetic caret using the nearest run. This avoids the `HRESULT 0x80004005` that occurred when re-entering the same text object after the first input and selecting a caret position.

When reusing DWrite artifacts, the Wine commit, baseline blob, per-patch SHA-256, DLL SHA-256, and `PROVENANCE.txt` are all verified. Stale intermediate builds are never reused as current artifacts.

### Wine d2d1

AviUtl2's timeline draws labels such as object names with `ID2D1RenderTarget::DrawTextLayout()` and `D2D1_DRAW_TEXT_OPTIONS_CLIP`. Wine's d2d1 ignored this CLIP option, so long labels overflowed the object rectangle.

`DrawTextLayout()` now computes a clip rectangle from the layout metrics and restricts drawing with `PushAxisAlignedClip()` / `PopAxisAlignedClip()`.

Patch:

```text
patches/wine/0004-implement-d2d1-draw-text-clip.patch
```

### Preview playback stop latency (fixed)

Stopping preview playback used to take 0.6-0.9 s, and mouse clicks did nothing while playing. The cause was not `BufferTime` or the audio backend: AviUtl2's playback loop waits with `MsgWaitForMultipleObjects()` on `[frame-event ..., message-queue]` and only pumps messages when the queue (the last handle) wins the wait. Wine returns the lowest-numbered signalled handle on ties, and the frame event is essentially always signalled, so input stayed unpumped and `WM_SETCURSOR` was never re-evaluated (the stuck busy cursor).

The fix is a binary hook inside GE-Proton's `user32.dll`: the `MsgWaitForMultipleObjects` export is redirected to a code cave that reproduces the original call and reports the queue as signalled when input is pending - only inside `aviutl2.exe`. Stop and click handling are now immediate; `BufferTime` remains at its default of 500.

Apply, verify, or revert it with:

```bash
python3 scripts/patch-user32-msgwait.py           # apply (backs up to user32.dll.stock)
python3 scripts/patch-user32-msgwait.py --check   # verify; exit 0 iff patched
python3 scripts/patch-user32-msgwait.py --revert  # restore the stock DLL

fish scripts/install-user32-msgwait.fish <GE_PROTON_ROOT>  # apply + verify a whole runner
```

The interactive setup applies the hook automatically in the `full`, `artifacts`, and `deploy` modes, and the `validate` mode fails if it is missing, so every runner this repository produces carries the fix.

Details: [`docs/TECHNICAL-NOTES.md`](docs/TECHNICAL-NOTES.md).

### L-SMASH Works / NVDEC

L-SMASH Works r1284 is rebuilt so FFmpeg hardware frames are transferred to CPU-side frames before output:

```c
av_hwframe_transfer_data()
```

Custom artifacts are protected from being overwritten by bulk Catalog updates by stopping updates of the target package and verifying with `cmp` after deployment.

## Changes from the original repository

This repository is a fork of [`AlexanderGG-0520/aviutl2-linux-patches`](https://github.com/AlexanderGG-0520/aviutl2-linux-patches). Everything in the original work is kept; this fork additionally contains:

| area | change |
| --- | --- |
| DXVK | Intel GPU preview fix in `0001-aviutl2-format-support.patch`: SSE4.1 streaming-read shadow buffer for the write-combined readback (removes black bars, ~28 fps -> ~113 fps on Intel Meteor Lake) |
| Wine d2d1 | `0004-implement-d2d1-draw-text-clip.patch`: honor `D2D1_DRAW_TEXT_OPTIONS_CLIP` in `DrawTextLayout()` so timeline labels stay inside the object rectangle |
| Wine user32 | Stop-latency fix: code-cave hook in `user32!MsgWaitForMultipleObjects` restricted to `aviutl2.exe` (`scripts/patch-user32-msgwait.py`, `scripts/user32-msgwait-cave.S`, `scripts/install-user32-msgwait.fish`) |
| Setup | The installer now applies the user32 hook in the `full`, `artifacts`, and `deploy` modes, and `validate` fails when the hook is missing |
| Setup | Wine `WindowMetrics` normalization during prefix configuration |
| Setup | `glslang` and Fedora X11 development packages added to the dependency lists |
| Docs | `README.md` and `docs/TECHNICAL-NOTES.md` fully translated to English, including the stop-latency root cause, the hook's RVAs, and why `win32u.so` cannot be swapped between Wine builds |
| Docs | Corrected stop-latency notes: `BufferTime` does not affect it (the earlier "20 ms with BufferTime=100" claim was a mismeasurement) |
| Docs | AI-assistance disclosure |

## Quick setup

```bash
git clone https://github.com/LagTech123/aviutl2-linux-patches.git
cd aviutl2-linux-patches
fish scripts/setup-aviutl2-interactive.fish --mode full
```

The interactive setup processes the following in order:

1. Install dependencies and run command preflight
2. Fetch stock GE-Proton
3. Clean build of patched DWrite
4. Create the AviUtl2-specific runner
5. Build patched DXVK
6. Prepare fonts, NVIDIA wrappers, and L-SMASH Works
7. Build the Wine prefix and deploy payloads
8. Registry, DLL overrides, and IME settings
9. Diagnostic launch
10. Manual verification of the GUI, text re-editing, and Mozc

Stock `GE-Proton11-1` is never modified directly; a separate AviUtl2-specific runner directory is created instead. The only replacement target is the PE file

```text
files/lib/wine/x86_64-windows/dwrite.dll
```

plus the binary hook applied to

```text
files/lib/wine/x86_64-windows/user32.dll
```

by `scripts/install-user32-msgwait.fish` (which wraps `scripts/patch-user32-msgwait.py`). The setup runs it for you in the `full`, `artifacts`, and `deploy` modes. `dwrite.so` is never replaced.

## Run modes

| mode | contents |
| --- | --- |
| `full` | artifact build, prefix deployment, diagnostic launch |
| `artifacts` | create artifacts such as DWrite, DXVK, and L-SMASH Works |
| `deploy` | deploy existing artifacts into the prefix |
| `validate` | verify the current runtime, artifacts, and configuration |
| `diagnose` | diagnostic launch with logs (equivalent to Section 13) |
| `launch` | normal launch of the verified environment |
| `catalog` | configure the official AviUtl2 Catalog and the fixed Lutris wrapper |

Examples:

```fish
fish scripts/setup-aviutl2-interactive.fish --mode diagnose
fish scripts/setup-aviutl2-interactive.fish --mode catalog
```

If dependencies are already installed manually:

```fish
fish scripts/setup-aviutl2-interactive.fish \
    --mode full \
    --skip-dependencies
```

## Supported package managers

| distribution family | manager | status |
| --- | --- | --- |
| CachyOS / Arch Linux | `pacman` | verified on real hardware |
| Debian / Ubuntu | `apt-get` | package mapping implemented, awaiting full real-hardware run |
| Fedora | `dnf` / `dnf5` | package mapping implemented; the AviUtl2 runtime itself is verified on Fedora 45 with Intel graphics, but the installer's dependency run has not been completed end-to-end on Fedora |

NVIDIA drivers and distribution-specific repositories are never modified automatically. Outside Arch, it is assumed that an existing driver provides the required 64-bit / 32-bit Vulkan userspace libraries.

See [`docs/PACKAGE-MANAGERS.md`](docs/PACKAGE-MANAGERS.md) for details.

## Official AviUtl2 Catalog and Lutris

This project does not re-implement the Catalog for Linux; it runs the official Windows AviUtl2 Catalog inside the verified Wine environment.

```text
Lutris Linux Runner
  -> fixed local wrapper
    -> verified prefix
      -> patched GE-Proton
        -> custom DXVK settings
```

Lutris is never trusted to create Wine runners or new prefixes. Registration with Lutris only proceeds after standalone wrapper launches of AviUtl2 and the Catalog, Catalog GUI verification, and URL handler re-registration all succeed.

```fish
fish scripts/setup-aviutl2-interactive.fish --mode catalog
```

See [`docs/LUTRIS-CATALOG.md`](docs/LUTRIS-CATALOG.md) for details.

## Verification scope and caveats

The two real-hardware verification targets are CachyOS with an NVIDIA GPU and Fedora 45 with an Intel Meteor Lake GPU. The following are unverified or only partially verified:

- AMD GPUs
- Intel GPUs other than Meteor Lake (Mesa ANV); other drivers (Intel proprietary, other Mesa generations) are untested
- GE-Proton versions other than 11-1
- DXVK versions other than 2.7.1
- Full setup runs on Debian / Ubuntu / Fedora
- All codecs, pixel formats, IMEs, and desktop environments

"Worked in the original environment" and "reproducible in every environment" are treated as separate claims. Failures are never counted as successes; artifacts, runtimes, diagnostic logs, and GUI verification are gated step by step.

## Documentation

| document | contents |
| --- | --- |
| [`docs/INSTALLATION.md`](docs/INSTALLATION.md) | authoritative build, deployment, and diagnostic procedures |
| [`docs/PACKAGE-MANAGERS.md`](docs/PACKAGE-MANAGERS.md) | dependencies per package manager |
| [`docs/DWRITE-CLEAN-BUILD.md`](docs/DWRITE-CLEAN-BUILD.md) | clean build of patched DWrite |
| [`docs/LUTRIS-CATALOG.md`](docs/LUTRIS-CATALOG.md) | official Catalog and fixed Lutris wrapper |
| [`docs/REPRODUCTION.md`](docs/REPRODUCTION.md) | reproduction procedures and stop conditions |
| [`docs/STATUS.md`](docs/STATUS.md) | progress records per environment |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | triage of problems that actually occurred |
| [`docs/TECHNICAL-NOTES.md`](docs/TECHNICAL-NOTES.md) | technical notes on DXVK, DWrite, d2d1, the user32 stop-latency hook, and L-SMASH Works |

Principal scripts:

```text
scripts/setup-aviutl2-interactive.fish
scripts/build-dwrite-clean.fish
scripts/launch-aviutl2.fish
scripts/patch-user32-msgwait.py
scripts/install-user32-msgwait.fish
scripts/manage-aviutl2-catalog-lutris.sh
scripts/install-l-smash-works-nvdec.fish
```

## AI disclosure

This project was created with the assistance of AI coding tools. The
compatibility patches, scripts, and documentation were largely written and
iterated on by AI agents, and the fixes were exercised in a live AviUtl2
environment with the results confirmed by the maintainer. The verification
claims in this repository refer to that hands-on testing. Use at your own
risk.

## License

The scripts, patches, and documentation in this repository are under the [`MIT License`](LICENSE).

AviUtl2 itself, GE-Proton, Wine, DXVK, L-SMASH Works, the AviUtl2 Catalog, and all plugins remain the property of their respective authors and projects.
