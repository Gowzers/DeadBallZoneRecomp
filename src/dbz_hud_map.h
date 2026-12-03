/*
 * DBZ: Dead Ball Zone -- GAME.EXE match HUD packet map, shared by the trusted
 * HUD plugins (src/dbz_widescreen.c, src/dbz_compact_hud.c).
 *
 * GAME builds its 2D packets at fixed offsets of two per-frame-buffer bases
 * (docs/widescreen.md). The plugins only
 * read guest RAM through these helpers; nothing here writes it.
 */
#ifndef DBZ_HUD_MAP_H
#define DBZ_HUD_MAP_H

#include "mod_plugins.h"

#include <stdint.h>

/* GAME.EXE (load 0x80020000) addresses. */
#define DBZ_GAMEPLAY_STATE_ADDR 0x8007BE0Cu /* GAME's config-block pointer */
#define DBZ_GAMEPLAY_STATE_GAME 0x80018F0Cu /* ... its value while GAME runs */
#define DBZ_CONFIG_WIDTH_OFF    0x0BE8u     /* config block: frame width W */
#define DBZ_SETUP_FLAG_ADDR     0x8007BED8u /* s16: 1 on weapon setup / pause */
#define DBZ_MODE_HANDLER_ADDR   0x8007CE84u /* GAME's per-frame mode handler */
#define DBZ_MODE_STATS          0x80028F98u /* ... quarter break / stats screen */

static const uint32_t dbz_frame_buffers[2] = { 0x8008D4A0u, 0x8009D7DCu };
#define DBZ_FB_PACKETS_OFF 0x10324u /* P = *(fb + this) */
#define DBZ_FB_HUD_OFF     0x10330u /* H = *(fb + this) */

/* Fixed HUD packet windows, P_TAG offsets from P (first, last), stride
 * 0x28 (10-word FT4 slots). Text glyphs (names, scores, clock, QTR, kickoff
 * weapon counts), energy bars, kickoff weapon-icon columns. */
typedef struct { uint32_t first, last; } DbzWindow;
static const DbzWindow dbz_hud_windows[] = {
    { 0x7DF0u, 0x8B88u },
    { 0xCDF0u, 0xCF08u },
    { 0xD200u, 0xD480u },
};
#define DBZ_HUD_WINDOW_COUNT (sizeof dbz_hud_windows / sizeof dbz_hud_windows[0])
#define DBZ_SLOT_STRIDE 0x28u

/* Kickoff block slots inside the windows (C1): weapon counts (text) and the
 * weapon-icon columns. */
#define DBZ_KICKOFF_TEXT_FIRST  0x81B0u
#define DBZ_KICKOFF_TEXT_LAST   0x8278u
#define DBZ_KICKOFF_ICONS_FIRST 0xD2C8u
#define DBZ_KICKOFF_ICONS_LAST  0xD480u

/* Bottom message bar (replay "R", "SCORED :" + scorer name, ball icon): GAME
 * draws its pieces in the same HUD windows, at y >= 194 under a Gouraud bar
 * at y 190-220 (static packet, never tagged). Any window packet starting at
 * or below this row belongs to the bar and must stay with it (the kickoff
 * block ends at y 181; (docs/widescreen.md). */
#define DBZ_MSG_BAR_TOP 188

#define DBZ_BAND_OFF 0x3A8u /* P_TAG offset from H: top band, POLY_G4 y 0-56 */
#define DBZ_BAND_BOTTOM 56  /* its bottom row */

/* Kickoff red/blue panels behind the weapon columns (static POLY_G4 packets,
 * x 0-96 and 416-512, y 56-181, one pair per frame buffer: FB1 frames draw
 * the first pair, FB0 frames the second). */
typedef struct { uint32_t tag; int edges; } DbzPanel;
static const DbzPanel dbz_panels[] = {
    { 0x8008B5D0u, PSX_MOD_REVEAL_EDGE_LEFT },
    { 0x8008B5F4u, PSX_MOD_REVEAL_EDGE_RIGHT },
    { 0x8008B63Cu, PSX_MOD_REVEAL_EDGE_LEFT },
    { 0x8008B660u, PSX_MOD_REVEAL_EDGE_RIGHT },
};
#define DBZ_PANEL_COUNT (sizeof dbz_panels / sizeof dbz_panels[0])

static inline int dbz_ram_pointer(uint32_t p, uint32_t span) {
    uint32_t phys = p & 0x1FFFFFFFu;
    return (p & 0xE0000000u) == 0x80000000u && (p & 3u) == 0 &&
           phys < 0x00200000u && span <= 0x00200000u - phys;
}

/* Frame buffer GAME is building this frame ($gp+0xF90): the frame loop swaps
 * it at its top (0x800228E0), the mode handler builds that buffer and the same
 * iteration draws it. */
#define DBZ_BUILD_FB_ADDR 0x8007CD84u

/* Team menu (quarter break, CROSS): only its handler writes this word, an
 * animation phase (abs vblank >> 1) & 7 stored at 0x80027FE0, so it changes
 * every 2 vblanks while that menu is up and never otherwise. */
#define DBZ_TEAM_MENU_PHASE_ADDR 0x8007CA84u

/* Per-buffer memory of the gate (docs/widescreen.md). A
 * menu's exit (0x8002A18C) clears the setup flag inside the menu's own build
 * and then waits for the buttons to be released, so the buffer that menu built
 * is drawn after the flag is already 0 ("REPLAY OR EXIT?" after full time, the
 * weapon-setup dialog at kickoff). The team menu is also drawn once more by the
 * first build after its exit, with every flag clear. Tagging those threw the
 * menu's text to the wide edges for one frame. So a buffer is tagged only if
 * GAME started building it with the gate open and the gate stayed open since;
 * after the team menu, the first buffer started after the gate opens is
 * skipped too. (Not after the weapon setup or the pause menu: their first
 * build is the live HUD.) Starts closed: nothing is tagged until then. */
typedef struct {
    uint32_t cur, phase;
    int closed[2];
    int was_closed, team_menu, grace;
} DbzBufferLatch;
#define DBZ_BUFFER_LATCH_INIT { 0u, 0u, { 1, 1 }, 1, 0, 0 }

static inline void dbz_latch_update(DbzBufferLatch* l, int gate_closed) {
    uint32_t cur = psx_mod_read_word(DBZ_BUILD_FB_ADDR);
    uint32_t phase = psx_mod_read_word(DBZ_TEAM_MENU_PHASE_ADDR);
    int b = cur == dbz_frame_buffers[0] ? 0 : cur == dbz_frame_buffers[1] ? 1 : -1;
    if (gate_closed) {
        if (l->was_closed && phase != l->phase) l->team_menu = 1;
        l->was_closed = 1;
    } else if (l->was_closed) {       /* gate just opened */
        l->was_closed = 0;
        l->grace = l->team_menu;
        l->team_menu = 0;
    }
    l->phase = phase;
    if (b < 0) {                      /* not GAME's frame loop */
        l->closed[0] = l->closed[1] = 1;
    } else if (cur != l->cur) {       /* GAME started building buffer b */
        l->closed[b] = gate_closed || l->grace;
        if (!gate_closed) l->grace = 0;
    } else if (gate_closed) {
        l->closed[b] = 1;
    }
    l->cur = cur;
}

/* Nonzero when frame buffer b was built with the gate open throughout. */
static inline int dbz_buffer_taggable(const DbzBufferLatch* l, unsigned b) {
    return b < 2u && !l->closed[b];
}

/* Match HUD gate: GAME running, not on the weapon setup or paused (both set
 * the flag), not on the quarter-break stats screen (it clears the flag for a
 * few frames, and that frame stays up while GAME unloads: section 15), W read
 * from GAME's config block. Returns W, or 0 when the HUD plugins must not tag
 * (counting the setup / width reasons). Updates the caller's buffer latch:
 * call it every vblank, and tag only buffers dbz_buffer_taggable() accepts. */
static inline int32_t dbz_match_hud_width_raw(const char* skip_setup,
                                              const char* skip_width) {
    uint32_t config = psx_mod_read_word(DBZ_GAMEPLAY_STATE_ADDR);
    if (config != DBZ_GAMEPLAY_STATE_GAME) return 0;
    if (psx_mod_read_half(DBZ_SETUP_FLAG_ADDR) != 0 ||
        psx_mod_read_word(DBZ_MODE_HANDLER_ADDR) == DBZ_MODE_STATS) {
        psx_mod_counter_add(skip_setup, 1u);
        return 0;
    }
    int32_t width = (int32_t)psx_mod_read_word(config + DBZ_CONFIG_WIDTH_OFF);
    if (width < 256 || width > 640) {
        psx_mod_counter_add(skip_width, 1u);
        return 0;
    }
    return width;
}

static inline int32_t dbz_match_hud_width(DbzBufferLatch* latch,
                                          const char* skip_setup,
                                          const char* skip_width) {
    int32_t width = dbz_match_hud_width_raw(skip_setup, skip_width);
    dbz_latch_update(latch, width == 0);
    return width;
}

/* P and H of frame buffer b; 0 when they don't look like packet areas. */
static inline int dbz_frame_bases(unsigned b, uint32_t* p, uint32_t* h) {
    uint32_t fb = dbz_frame_buffers[b];
    *p = psx_mod_read_word(fb + DBZ_FB_PACKETS_OFF);
    *h = psx_mod_read_word(fb + DBZ_FB_HUD_OFF);
    return dbz_ram_pointer(*p, 0xD4B0u) && dbz_ram_pointer(*h, 0x400u);
}

/* Bounding box of the drawing command at `cmd` (the word after the P_TAG):
 * polygons (GP0 0x20-0x3F) and rectangles (0x60-0x7F). 0 for anything else. */
typedef struct { int32_t x0, x1, y0, y1; } DbzBox;

static inline int dbz_in_message_bar(const DbzBox* box) {
    return box->y0 >= DBZ_MSG_BAR_TOP;
}

static inline int32_t dbz_s16(uint32_t v) { return (int32_t)(int16_t)(v & 0xFFFFu); }

static inline int dbz_cmd_box(uint32_t cmd, DbzBox* box) {
    uint32_t w0 = psx_mod_read_word(cmd);
    uint32_t op = w0 >> 24;
    if (op >= 0x20u && op <= 0x3Fu) {
        int verts = (op & 0x08u) ? 4 : 3;
        int textured = (op & 0x04u) != 0;
        int gouraud = (op & 0x10u) != 0;
        uint32_t at = cmd + 4u;
        for (int v = 0; v < verts; v++) {
            if (gouraud && v > 0) at += 4u; /* colour of vertex v */
            uint32_t xy = psx_mod_read_word(at);
            int32_t x = dbz_s16(xy), y = dbz_s16(xy >> 16);
            at += 4u;
            if (textured) at += 4u;         /* UV (+ CLUT / tpage) */
            if (v == 0 || x < box->x0) box->x0 = x;
            if (v == 0 || x > box->x1) box->x1 = x;
            if (v == 0 || y < box->y0) box->y0 = y;
            if (v == 0 || y > box->y1) box->y1 = y;
        }
        return 1;
    }
    if (op >= 0x60u && op <= 0x7Fu) {
        uint32_t xy = psx_mod_read_word(cmd + 4u);
        int32_t w, h;
        switch ((op >> 3) & 3u) {
        case 0: {
            uint32_t wh = psx_mod_read_word(cmd + ((op & 4u) ? 12u : 8u));
            w = (int32_t)(wh & 0x3FFu);
            h = (int32_t)((wh >> 16) & 0x1FFu);
            break;
        }
        case 1: w = h = 1; break;
        case 2: w = h = 8; break;
        default: w = h = 16; break;
        }
        box->x0 = dbz_s16(xy);
        box->x1 = box->x0 + w;
        box->y0 = dbz_s16(xy >> 16);
        box->y1 = box->y0 + h;
        return 1;
    }
    return 0;
}

#endif
