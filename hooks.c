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

void monopoly_init(void) {
    rt_resolve_hook = resolve_call;
    wm_main_rank_hook = main_window_rank;
    wm_all_dialogs_modal = 1;
}
