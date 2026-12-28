/* Monopoly-specific runtime hooks. */
#include "wm.h"

/* The game's object system calls methods through small stubs (JSR lookup(A5) ; JMP (A0)) that
 * search per-class selector tables at run time. A static recompiler cannot follow a jump to a
 * computed address, so indirect calls that land on such a stub are resolved here instead: this
 * is the lookup routine at 0x23C12 done natively, returning the method's real address. */
#define METHOD_LOOKUP 0x23C12u

static uint32_t object_method_lookup(void) {
    uint32_t ret = RD32(A(7));
    uint16_t selector = RD16(ret - 2);
    uint32_t object = RD32(RD32(A(7) + 4));
    for (int guard = 0; guard < 1024; guard++) {
        uint32_t table = (A(5) + (int16_t)RD16(object)) & ADDR_MASK;
        uint16_t count = RD16(table);
        table += 2;
        for (;;) {
            int16_t target_off = (int16_t)RD16(table);
            uint16_t entry_selector = RD16(table + 2);
            table += 4;
            if (entry_selector == selector)
                return (A(5) + target_off) & ADDR_MASK;
            count = (uint16_t)(count - 1);
            if (count == 0xFFFFu) break;
        }
        object = table;
    }
    rt_fatal("object method selector %04X not found", selector);
    return 0;
}

static uint32_t resolve_call(uint32_t addr) {
    if (RD16(addr) == 0x4EAD && RD16(addr + 4) == 0x4ED0) {
        uint32_t lookup_entry = (A(5) + (int16_t)RD16(addr + 2)) & ADDR_MASK;
        if (RD16(lookup_entry) == 0x4EF9 && RD32(lookup_entry + 2) == METHOD_LOOKUP)
            return object_method_lookup();
    }
    return addr;
}

/* The board (a plain box without a close box) is the game's main window and carries the menu
 * bar while dialogs open and while the game runs; the status panel and the deed windows are
 * secondary. While a splash dialog is the only real window, the runtime falls back to it. */
static int main_window_rank(uint32_t w) {
    int proc = wm_proc_id(w), go_away = RD8(w + W_GOAWAY);
    if (proc == 8) return 1;
    if (!go_away && proc == 2) return 4;
    return go_away ? 2 : 3;
}

/* The game runs New Player, Options and similar dialogs through ModalDialog, and those block its
 * other windows. Buy, Jail, Auction and Confirm Trade are served by the main event loop, which
 * passes every event to IsDialogEvent, so that the player can raise cash by mortgaging or trading
 * before answering. Both kinds have ordinary window frames; the call in use tells them apart. */
void t_ModalDialog(uint32_t op);
void t_IsDialogEvent(uint32_t op);

static void set_dialogs_block(int block) {
    if (wm_all_dialogs_modal == block) return;
    wm_all_dialogs_modal = block;
    wm_redraw_all();
}

static void modal_dialog(uint32_t op) {
    set_dialogs_block(1);
    t_ModalDialog(op);
}

static void is_dialog_event(uint32_t op) {
    set_dialogs_block(0);
    t_IsDialogEvent(op);
}

/* Operating system queues: a header (flags, first, last) and elements that start with a link to
 * the next one. The game keeps the selected deeds in one, and mortgages and trades from it. */
#define Q_HEAD 2
#define Q_TAIL 6
#define Q_ERR 0xFFFFFFFFu

static void enqueue(uint32_t op) {
    (void)op;
    uint32_t element = A(0), queue = A(1), tail = RD32(queue + Q_TAIL);
    WR32(element, 0);
    WR32(tail ? tail : queue + Q_HEAD, element);
    WR32(queue + Q_TAIL, element);
    D(0) = 0;
}

/* The removed element keeps its link: the game follows it to the next selected deed. */
static void dequeue(uint32_t op) {
    (void)op;
    uint32_t element = A(0), queue = A(1), previous = 0;
    uint32_t at = RD32(queue + Q_HEAD);
    while (at && at != element) {
        previous = at;
        at = RD32(at);
    }
    if (!at) {
        D(0) = Q_ERR;
        return;
    }
    WR32(previous ? previous : queue + Q_HEAD, RD32(element));
    if (RD32(queue + Q_TAIL) == element) WR32(queue + Q_TAIL, previous);
    D(0) = 0;
}

/* The game plays many effects synchronously, through SndPlay with a nil channel, which
 * stalls the whole program for the sound's duration. Give those calls a real channel and
 * ask for async playback so the game keeps running while the sound plays. */
void t_SndNewChannel(uint32_t op);
void t_SndPlay(uint32_t op);

static uint32_t sound_channel;

static int ensure_sound_channel(void) {
    if (sound_channel) return 1;
    uint32_t save = A(7);
    uint32_t chanp = mm_new_ptr(4);
    if (!chanp) return 0;
    WR32(chanp, 0);
    PUSH16(0);
    PUSH32(chanp);
    PUSH16(0);
    PUSH32(0);
    PUSH32(0);
    t_SndNewChannel(0);
    int16_t err = (int16_t)RD16(save - 2);
    A(7) = save;
    if (!err) sound_channel = RD32(chanp);
    mm_dispose_ptr(chanp);
    return sound_channel != 0;
}

static void play_sound_without_waiting(uint32_t op) {
    uint32_t sp = A(7);
    int async = (RD16(sp) >> 8) != 0;
    uint32_t ch = RD32(sp + 6);
    if (!ch && ensure_sound_channel()) {
        ch = sound_channel;
        WR32(sp + 6, ch);
    }
    if (ch && !async) WR16(sp, 0x0100);
    t_SndPlay(op);
}

void monopoly_init(void) {
    rt_resolve_hook = resolve_call;
    wm_main_rank_hook = main_window_rank;
    trap_register(0xA991, modal_dialog);
    trap_register(0xA97F, is_dialog_event);
    trap_register(0xA96F, enqueue);
    trap_register(0xA96E, dequeue);
    trap_register(0xA805, play_sound_without_waiting);
}
