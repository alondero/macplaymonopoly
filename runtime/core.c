/* Process startup, A5 world construction, dynamic dispatch and trap routing. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include "runtime.h"

CPU cpu;
uint8_t *mem;
int rt_trace_traps;
int rt_lag_trace;
int screen_w = 640, screen_h = 480;
bool screen_fixed;

static TrapFn tb_traps[1024];
static TrapFn os_traps[256];

static double monotonic_ms(void) {
    static LARGE_INTEGER freq, t0;
    LARGE_INTEGER t;
    if (!freq.QuadPart) {
        QueryPerformanceFrequency(&freq);
        QueryPerformanceCounter(&t0);
    }
    QueryPerformanceCounter(&t);
    return (double)(t.QuadPart - t0.QuadPart) * 1000.0 / (double)freq.QuadPart;
}

static void log_sanitized(const char *prefix, const char *fmt, va_list ap) {
    va_list copy;
    va_copy(copy, ap);
    int n = vsnprintf(NULL, 0, fmt, copy);
    va_end(copy);
    if (n < 0) return;
    char *buf = (char *)malloc((size_t)n + 1);
    if (!buf) return;
    vsnprintf(buf, (size_t)n + 1, fmt, ap);
    if (prefix) fputs(prefix, stderr);
    for (int i = 0; i < n; i++) {
        unsigned char c = (unsigned char)buf[i];
        fputc(c < 0x80 ? c : '?', stderr);
    }
    free(buf);
}

void rt_log(const char *fmt, ...) {
    if (rt_lag_trace) fprintf(stderr, "lag %.3f ", monotonic_ms());
    va_list ap;
    va_start(ap, fmt);
    log_sanitized(NULL, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
}

void rt_lag(const char *fmt, ...) {
    if (!rt_lag_trace) return;
    fprintf(stderr, "lag %.3f ", monotonic_ms());
    va_list ap;
    va_start(ap, fmt);
    log_sanitized(NULL, fmt, ap);
    va_end(ap);
    fputc(10, stderr);
    fflush(stderr);
}

static int measure_active;
static unsigned measure_draws;
static double measure_input_wall, measure_draw_wall;

void rt_measure_input(void) {
    measure_active = 1;
    measure_draws = 0;
    measure_input_wall = measure_draw_wall = monotonic_ms();
}

void rt_measure_draw(void) {
    if (!measure_active) return;
    measure_draws++;
    measure_draw_wall = monotonic_ms();
}

int rt_measure_report(const char *path) {
    FILE *f = fopen(path, "w");
    if (!f) return 0;
    fprintf(f, "wall_ms=%.3f\ndraws=%u\n", measure_draw_wall - measure_input_wall, measure_draws);
    fclose(f);
    measure_active = 0;
    return 1;
}

static void dump_state(void) {
    fprintf(stderr, "  D: %08X %08X %08X %08X %08X %08X %08X %08X\n", D(0), D(1), D(2), D(3), D(4), D(5), D(6), D(7));
    fprintf(stderr, "  A: %08X %08X %08X %08X %08X %08X %08X %08X\n", A(0), A(1), A(2), A(3), A(4), A(5), A(6), A(7));
    fprintf(stderr, "  stack:");
    for (int i = 0; i < 12; i++) fprintf(stderr, " %08X", RD32(A(7) + 4 * i));
    fprintf(stderr, "\n");
}

void rt_fatal(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    log_sanitized("FATAL: ", fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    dump_state();
    fflush(stderr);
    plat_shutdown();
    exit(3);
}

void rt_fatal_at(uint32_t pc, const char *msg) { rt_fatal("%s at 68k pc %06X", msg, pc); }

typedef struct { char key[64]; } WarnKey;
static WarnKey warned[256];
static int nwarned;
void rt_warn_once(const char *key, const char *fmt, ...) {
    for (int i = 0; i < nwarned; i++)
        if (!strcmp(warned[i].key, key)) return;
    if (nwarned < 256) snprintf(warned[nwarned++].key, 64, "%s", key);
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "warning: ");
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
}

Func68k rt_lookup(uint32_t addr) {
    addr &= ADDR_MASK;
    uint32_t jt = LAYOUT_A5 + rt_jump_table_offset;
    if (addr >= jt && addr < jt + rt_jump_table_size && RD16(addr) == 0x4EF9) addr = RD32(addr + 2) & ADDR_MASK;
    int lo = 0, hi = rt_function_count - 1;
    while (lo <= hi) {
        int mid = (lo + hi) / 2;
        if (rt_functions[mid].addr == addr) return rt_functions[mid].fn;
        if (rt_functions[mid].addr < addr) lo = mid + 1; else hi = mid - 1;
    }
    return NULL;
}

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

void rt_call(uint32_t addr) {
    if (RD16(addr) == 0x4EAD && RD16(addr + 4) == 0x4ED0) {
        uint32_t lookup_entry = (A(5) + (int16_t)RD16(addr + 2)) & ADDR_MASK;
        if (RD16(lookup_entry) == 0x4EF9 && RD32(lookup_entry + 2) == 0x23C12)
            addr = object_method_lookup();
    }
    Func68k fn = rt_lookup(addr);
    if (!fn) rt_fatal("call to unknown code address %06X", addr);
    fn();
}

/* Indirect JMP leaving the current function: a tail call when the target is a
 * known function, otherwise a return into some caller's continuation. */
void rt_tail_jump(uint32_t addr) {
    Func68k fn = rt_lookup(addr);
    if (fn) fn();
}

int rt_poll_counter = 4096;
uint32_t rt_poll_pc;
static int in_poll;

void rt_poll(void) {
    rt_poll_counter = 4096;
    if (in_poll) return;
    in_poll = 1;
    CPU saved = cpu;
    if (rt_trace_traps > 1) rt_log("poll at %06X", rt_poll_pc);
    if (plat_headless) plat_sleep_ms(1);
    ticks_update();
    cpu = saved;
    in_poll = 0;
}

void call68k(uint32_t addr) {
    uint32_t saved_pc = cpu.pc;
    PUSH32(LAYOUT_CALLBACK_RET);
    rt_call(addr);
    if (cpu.pc != LAYOUT_CALLBACK_RET) rt_fatal("callback %06X returned to %06X", addr, cpu.pc);
    cpu.pc = saved_pc;
}

void trap_register(uint32_t op, TrapFn fn) {
    if (op & 0x0800) tb_traps[op & 0x3FF] = fn;
    else os_traps[op & 0xFF] = fn;
}

int trap_is_registered(uint32_t op) {
    return (op & 0x0800) ? tb_traps[op & 0x3FF] != NULL : os_traps[op & 0xFF] != NULL;
}

void TRAP(uint32_t op) {
    ticks_update();
    if (rt_trace_traps) rt_log("trap %04X %s  A7=%06X", op, trap_name(op), A(7));
    if (op & 0x0800) {
        TrapFn fn = tb_traps[op & 0x3FF];
        if (!fn) rt_fatal("unimplemented toolbox trap %04X (%s)", op, trap_name(op));
        fn(op);
    } else {
        TrapFn fn = os_traps[op & 0xFF];
        if (!fn) rt_fatal("unimplemented OS trap %04X (%s)", op, trap_name(op));
        fn(op);
        log16(D(0));
    }
}

/* ---- Pascal string helpers ------------------------------------------------------- */
void pstr_to_c(uint32_t p, char *out, int max) {
    int n = p ? RD8(p) : 0;
    if (n > max - 1) n = max - 1;
    for (int i = 0; i < n; i++) out[i] = (char)RD8(p + 1 + i);
    out[n] = 0;
}

void c_to_pstr(const char *s, uint32_t p) {
    int n = (int)strlen(s);
    if (n > 255) n = 255;
    WR8(p, n);
    for (int i = 0; i < n; i++) WR8(p + 1 + i, (uint8_t)s[i]);
}

int pstr_eq_ci(uint32_t p, const char *s) {
    int n = RD8(p);
    if (n != (int)strlen(s)) return 0;
    for (int i = 0; i < n; i++) {
        int a = RD8(p + 1 + i), b = (uint8_t)s[i];
        if (a >= 'A' && a <= 'Z') a += 32;
        if (b >= 'A' && b <= 'Z') b += 32;
        if (a != b) return 0;
    }
    return 1;
}

/* ---- SYS area bump allocator ----------------------------------------------------- */
static uint32_t sys_next = LAYOUT_SYS_BASE;
uint32_t sys_alloc(uint32_t size) {
    uint32_t p = sys_next;
    sys_next = (sys_next + size + 15) & ~15u;
    if (sys_next > LAYOUT_SYS_END) rt_fatal("SYS area exhausted");
    memset(mem + p, 0, size);
    return p;
}

/* ---- startup ---------------------------------------------------------------------- */
static void init_lowmem(void) {
    uint32_t a5 = LAYOUT_A5;
    WR32(LM_CurrentA5, a5);
    WR32(LM_CurStackBase, a5 - rt_below_a5);
    WR32(LM_ApplLimit, a5 - rt_below_a5 - 0x80000);
    WR32(LM_HeapEnd, LAYOUT_HEAP_END);
    WR32(LM_MemTop, LAYOUT_MEM_SIZE);
    WR32(LM_BufPtr, a5 + rt_above_a5);
    WR32(LM_Lo3Bytes, 0x00FFFFFF);
    WR8(LM_CPUFlag, 2);
    WR16(LM_ROM85, 0x3FFF);
    WR8(LM_MMU32Bit, 0);
    WR16(LM_ScrVRes, 72);
    WR16(LM_ScrHRes, 72);
    WR32(LM_ScrnBase, LAYOUT_SCREEN_BASE);
    WR16(LM_MBarHeight, MBAR_H);
    WR8(LM_ResLoad, 1);
    WR16(LM_CurApRefNum, 1);
    WR16(LM_CurMap, 1);
    c_to_pstr("MONOPOLY", LM_CurApName);
    c_to_pstr("Finder", LM_FinderName);
    WR16(LM_SysFontFam, 0);
    WR16(LM_SysFontSize, 12);
    WR16(LM_ApFontID, 1);
    WR32(LM_RndSeed, 1);
    WR16(LM_FSFCBLen, 94);
    WR16(LM_SysEvtMask, 0xFFEF);
    WR32(LM_ROMBase, 0x00F80000);
}

/* Code was relocated against LAYOUT_STRS_BASE when it was recompiled. */
static void load_string_pool(void) {
    uint32_t len;
    const uint8_t *strs = rsrc_raw(FOURCC('S', 'T', 'R', 'S'), 0, &len);
    if (!strs) return;
    if (LAYOUT_STRS_BASE + len > LAYOUT_CODE_BASE) rt_fatal("STRS resource too large");
    memcpy(mem + LAYOUT_STRS_BASE, strs, len);
}

static void load_code(void) {
    for (int i = 0; i < rt_segment_count; i++)
        memcpy(mem + rt_segments[i].base, rt_segments[i].data, rt_segments[i].size);
    memcpy(mem + LAYOUT_A5 + rt_jump_table_offset, rt_jump_table, rt_jump_table_size);
}

void rt_init(bool headless, int scale, const char *script) {
    mem = (uint8_t *)calloc(LAYOUT_PIXELS_END + 64, 1);
    if (!mem) {
        fprintf(stderr, "out of memory\n");
        exit(1);
    }
    load_code();
    init_lowmem();
    plat_init(headless, scale);
    if (script) {
        script_load(script);
        script_exit_when_done = true;
    }
    mm_init();
    rsrc_init();
    load_string_pool();
    traps_register_all();
    A(5) = LAYOUT_A5;
    A(7) = LAYOUT_A5 - rt_below_a5;
    A(6) = 0;
}

int rt_main(int argc, char **argv) {
    plat_attach_console();
    bool headless = false;
    int scale = 0;
    const char *script = NULL;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--headless")) headless = true;
        else if (!strcmp(argv[i], "--trace-traps")) rt_trace_traps = 1;
        else if (!strcmp(argv[i], "--trace-lag")) rt_lag_trace = 1;
        else if (!strcmp(argv[i], "--trace-all")) rt_trace_traps = 2;
        else if (!strcmp(argv[i], "--script") && i + 1 < argc) script = argv[++i];
        else if (!strcmp(argv[i], "--scale") && i + 1 < argc) scale = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--data-dir") && i + 1 < argc) plat_set_data_dir(argv[++i]);
        else if (!strcmp(argv[i], "--screen") && i + 1 < argc) {
            if (sscanf(argv[++i], "%dx%d", &screen_w, &screen_h) != 2 || screen_w < 640 || screen_h < 480) {
                fprintf(stderr, "--screen needs WIDTHxHEIGHT, at least 640x480\n");
                return 2;
            }
            screen_fixed = true;
        }
        else if (!strcmp(argv[i], "--list-traps")) {
            traps_register_all();
            for (int t = 0; t < 1024; t++)
                if (tb_traps[t]) printf("%04X\n", 0xA800 | t);
            for (int t = 0; t < 256; t++)
                if (os_traps[t]) printf("%04X\n", 0xA000 | t);
            return 0;
        }
    }
    rt_init(headless, scale, script);
    PUSH32(LAYOUT_CALLBACK_RET);
    rt_call(rt_entry_point);
    plat_shutdown();
    return 0;
}

void traps_register_all(void) {
    os_register();
    mmtraps_register();
    rsrc_register();
    qd_register();
    text_register();
    wm_register();
    menu_register();
    event_register();
    dialog_register();
    ctl_register();
    te_register();
    list_register();
    sound_register();
    file_register();
    sane_register();
    misc_register();
    extern void monopoly_register(void);
    monopoly_register();
}
