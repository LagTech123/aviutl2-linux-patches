/* Code cave for the user32!MsgWaitForMultipleObjects stop-latency hook.
 *
 * Applied by scripts/patch-user32-msgwait.py to GE-Proton's
 * files/lib/wine/x86_64-windows/user32.dll (wine-11.0 build).
 *
 * The cave replicates the original export wrapper (which only re-orders the
 * arguments and tail-calls NtUserMsgWaitForMultipleObjectsEx) and adds one
 * override: if the wait was satisfied by an object handle (ret < count)
 * while the message queue also has pending input, report the queue as
 * signalled (ret = count) instead. AviUtl2's playback loop pumps messages
 * only when the call returns the queue index, so this makes space/click
 * handling and WM_SETCURSOR re-evaluation immediate.
 *
 * The override is restricted to aviutl2.exe (tail compare of
 * ProcessParameters->ImagePathName, read from the PEB) so other processes
 * keep the stock behaviour.
 *
 * Only volatile registers are used, so the rbp frame matches the
 * UNWIND_INFO emitted at the end of this file (no SAVE_NONVOL codes needed).
 *
 * Placeholder rip displacements (0x11111111 / 0x22222222) are fixed up by
 * patch-user32-msgwait.py once the final RVAs are known:
 *   call #1 -> IAT slot of NtUserMsgWaitForMultipleObjectsEx
 *   lea     -> target_str below
 *   call #2 -> IAT slot of NtUserGetQueueStatus
 *
 * Rebuild the blob embedded in the script with:
 *   as --64 -o /tmp/cave.o scripts/user32-msgwait-cave.S
 *   objcopy -O binary --only-section=.text /tmp/cave.o /tmp/cave.bin
 */
    .text
    .globl cave_start
cave_start:
    push   %rbp
    mov    %rsp,%rbp
    sub    $0x80,%rsp

    /* save incoming arguments */
    mov    %ecx,-0x28(%rbp)          /* nCount         */
    mov    %rdx,-0x30(%rbp)          /* pHandles       */
    mov    %r8,-0x38(%rbp)           /* bWaitAll       */
    mov    %r9,-0x40(%rbp)           /* dwMilliseconds */
    mov    0x30(%rbp),%eax           /* dwWakeMask (5th arg) */
    mov    %eax,-0x44(%rbp)

    /* original call: NtUserMsgWaitForMultipleObjectsEx(count, handles,
     *    timeout, mask, flags = bWaitAll) */
    mov    -0x28(%rbp),%ecx
    mov    -0x30(%rbp),%rdx
    mov    -0x40(%rbp),%r8
    mov    -0x44(%rbp),%r9d
    mov    -0x38(%rbp),%eax
    mov    %eax,0x20(%rsp)           /* arg5: dwFlags */
    call   *0x11111111(%rip)         /* IAT: NtUserMsgWaitForMultipleObjectsEx */
    mov    %eax,-0x48(%rbp)          /* ret */

    /* if (ret >= count) return ret;  (queue, timeout or failure) */
    cmp    -0x28(%rbp),%eax
    jae    .done
    /* if (!(mask & QS_ALLINPUT)) return ret; */
    testl  $0x1cff,-0x44(%rbp)
    jz     .done

    /* process name check: tail of ProcessParameters->ImagePathName
     * must be "aviutl2.exe" (case-insensitive, UTF-16) */
    mov    %gs:0x30,%rax             /* TEB  */
    mov    0x60(%rax),%rax           /* PEB  */
    mov    0x20(%rax),%rax           /* ProcessParameters */
    movzwl 0x60(%rax),%ecx           /* ImagePathName.Length */
    cmp    $22,%ecx                  /* need >= 11 WCHARs */
    jb     .done
    mov    0x68(%rax),%rdx           /* ImagePathName.Buffer */
    lea    -22(%rdx,%rcx),%r8        /* tail pointer */
    lea    0x22222222(%rip),%r9      /* "aviutl2.exe" UTF-16 */
    mov    $11,%r10d
.Lloop:
    movzwl (%r8),%eax
    cmp    $0x41,%ax                 /* 'A' */
    jb     .Lnoconv
    cmp    $0x5a,%ax                 /* 'Z' */
    ja     .Lnoconv
    add    $0x20,%ax                 /* to lower case */
.Lnoconv:
    cmp    (%r9),%ax
    jne    .done
    add    $2,%r8
    add    $2,%r9
    dec    %r10d
    jnz    .Lloop

    /* pending input?  GetQueueStatus(0x1cff), wake bits in HIWORD */
    mov    $0x1cff,%ecx
    call   *0x11111111(%rip)         /* IAT: NtUserGetQueueStatus */
    shr    $16,%eax
    test   %eax,%eax
    jz     .done
    /* yes: report the queue as signalled (ret = count) */
    mov    -0x28(%rbp),%eax
    jmp    .Lfin
.done:
    mov    -0x48(%rbp),%eax
.Lfin:
    leave
    ret

    .balign 2
target_str:                          /* "aviutl2.exe" UTF-16LE */
    .short 0x61,0x76,0x69,0x75,0x74,0x6c,0x32,0x2e,0x65,0x78,0x65
    .balign 4
unwind_info:                         /* UNWIND_INFO v1, prolog 8, 3 codes */
    .byte 0x01,0x00,0x08,0x03,0x05
    .byte 0x08,0xf2                  /* ALLOC_SMALL 0x80 */
    .byte 0x04,0x03                  /* SET_FPREG (mov rbp,rsp) */
    .byte 0x01,0x50                  /* PUSH_NONVOL rbp */
cave_end:
