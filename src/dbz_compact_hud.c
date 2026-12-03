/*
 * DBZ: Dead Ball Zone -- compact match HUD (trusted static plugin).
 *
 * GAME draws its match HUD below an empty CRT overscan margin: the highest
 * HUD row (team names) is y 22 of the 240-line frame, under a translucent
 * Gouraud band that covers y 0-56. This plugin raises every top-HUD piece
 * so the names sit `top_margin` rows below the top edge (default 6), and
 * shortens the band by the same amount (its bottom edge only, so the whole
 * authored gradient is kept, squeezed). The kickoff block (red/blue side
 * panels, weapon-icon columns and counts) rises with the band so it still
 * meets it. Nothing else moves: the off-screen indicator, the bottom message
 * bar, the weapon-setup dialog and the pause panel stay where GAME put them.
 *
 * Package mods/preloaded/packages/dbz.enhancement.compact_hud (default on;
 * option top_margin 0-22, 22 = the original layout). Independent of the
 * widescreen package: it works at 4:3 and 16:9 alike, and its offsets compose
 * with the widescreen plugin's horizontal anchors on the same packets.
 *
 * Mechanism: each vblank, for both frame buffers, tag the packets with the
 * framework's render-only vertical offset (psx_mod_offset_hud_primitive_y,
 * patch 0010). The plugin only reads guest RAM; tags are word guarded and
 * expire after two frames, so a packet GAME rewrites simply draws at its
 * original rows. Measurements: docs/widescreen.md.
 */
#include "dbz_hud_map.h"

#include <stdint.h>
#include <stdlib.h>

#define DBZ_COMPACT_PACKAGE "dbz.enhancement.compact_hud"
#define DBZ_COMPACT_FEATURE "compact_hud"
#define DBZ_COMPACT_OPTION  "top_margin"

#define DBZ_HUD_TOP_ROW        22 /* team names' top row (C1) */
#define DBZ_MARGIN_DEFAULT      6
#define DBZ_HUD_MEASURED_WIDTH 512 /* the only layout C1 measured */

static volatile int dbz_compact_margin = DBZ_MARGIN_DEFAULT;

static int dbz_parse_margin(const char* text) {
    char* end = NULL;
    long v = strtol(text, &end, 10);
    if (!text[0] || !end || *end || v < 0 || v > DBZ_HUD_TOP_ROW)
        return DBZ_MARGIN_DEFAULT;
    return (int)v;
}

static void dbz_compact_read_option(void) {
    char value[16];
    dbz_compact_margin = psx_mod_current_option_value(DBZ_COMPACT_OPTION, value,
                                                      sizeof value)
                             ? dbz_parse_margin(value)
                             : DBZ_MARGIN_DEFAULT;
}

static int dbz_in_range(uint32_t off, uint32_t first, uint32_t last) {
    return off >= first && off <= last;
}

static void dbz_compact_window(uint32_t p, const DbzWindow* win, int32_t d) {
    for (uint32_t off = win->first; off <= win->last; off += DBZ_SLOT_STRIDE) {
        DbzBox box;
        if (!dbz_cmd_box(p + off + 4u, &box)) continue;
        /* Top HUD: the piece starts inside the band. Kickoff block: by slot
         * (its counts and icons reach y 181). The bottom message bar's pieces
         * stay, also when GAME prints its text into kickoff slots. */
        if (dbz_in_message_bar(&box)) {
            psx_mod_counter_add("dbz_hud.kept", 1u);
            continue;
        }
        const int kickoff =
            dbz_in_range(off, DBZ_KICKOFF_TEXT_FIRST, DBZ_KICKOFF_TEXT_LAST) ||
            dbz_in_range(off, DBZ_KICKOFF_ICONS_FIRST, DBZ_KICKOFF_ICONS_LAST);
        if (!kickoff && box.y0 >= DBZ_BAND_BOTTOM) {
            psx_mod_counter_add("dbz_hud.kept", 1u);
            continue;
        }
        psx_mod_offset_hud_primitive_y(p + off, -d, -d);
        psx_mod_counter_add("dbz_hud.moved", 1u);
    }
}

static DbzBufferLatch dbz_hud_latch = DBZ_BUFFER_LATCH_INIT;

static void dbz_compact_vblank(void) {
    const int32_t d = DBZ_HUD_TOP_ROW - dbz_compact_margin;
    int32_t width = dbz_match_hud_width(&dbz_hud_latch, "dbz_hud.skip_setup",
                                        "dbz_hud.skip_width");
    if (d <= 0) return;
    if (!width) return;
    if (width != DBZ_HUD_MEASURED_WIDTH) {
        psx_mod_counter_add("dbz_hud.skip_width", 1u);
        return;
    }
    for (unsigned b = 0; b < 2; b++) {
        uint32_t p, h;
        if (!dbz_buffer_taggable(&dbz_hud_latch, b)) {
            psx_mod_counter_add("dbz_hud.skip_menu_buffer", 1u);
            continue;
        }
        if (!dbz_frame_bases(b, &p, &h)) {
            psx_mod_counter_add("dbz_hud.skip_base", 1u);
            continue;
        }
        for (unsigned i = 0; i < DBZ_HUD_WINDOW_COUNT; i++)
            dbz_compact_window(p, &dbz_hud_windows[i], d);
        /* The band keeps its top row and its gradient; only the bottom rises. */
        psx_mod_offset_hud_primitive_y(h + DBZ_BAND_OFF, 0, -d);
        psx_mod_counter_add("dbz_hud.band", 1u);
    }
    for (unsigned i = 0; i < DBZ_PANEL_COUNT; i++)
        psx_mod_offset_hud_primitive_y(dbz_panels[i].tag, -d, -d);
}

static void dbz_compact_activate(void) { dbz_compact_read_option(); }

/* The in-game overlay can change the margin on a running game. */
static int dbz_compact_option_changed(const char* option_id, const char* value) {
    (void)option_id;
    (void)value;
    dbz_compact_read_option();
    return 1;
}

PSX_MOD_CONSTRUCTOR(dbz_register_compact_hud_plugin) {
    (void)psx_mod_register_activation_plugin("dbz.compact_hud",
                                             dbz_compact_activate);
    (void)psx_mod_register_vblank_plugin("dbz.compact_hud", dbz_compact_vblank);
    (void)psx_mod_register_option_changed_plugin("dbz.compact_hud",
                                                 dbz_compact_option_changed);
}
