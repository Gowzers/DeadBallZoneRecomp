/*
 * DBZ: Dead Ball Zone -- 16:9 widescreen (trusted static plugin).
 *
 * On PSX, widescreen is owned by the mod catalog: the runtime clamps
 * game.toml's [video] aspect_ratio to 4:3, and a trusted plugin selects the
 * view when its feature is active (psxrecomp/docs/MOD_PACKAGES.md, "Trusted
 * static plugins"). The package is
 * mods/preloaded/packages/dbz.enhancement.widescreen (default on; turn it off
 * in <exe dir>/mods/state.toml or, later, the launcher's Mods page).
 *
 * Rendering is the framework's native-wide path ([widescreen] native_wide in
 * game.toml); [widescreen] gte_game_mode limits it to 3D frames, so 2D screens
 * (FEND menus, loading screens) stay 4:3. See docs/widescreen.md.
 *
 * Disabling the feature leaves the session at the runtime's 4:3 default: the
 * fixed display aspect is reset before every plan activation.
 *
 * Match HUD (docs/widescreen.md): GAME builds its HUD
 * packets at fixed offsets of two per-frame-buffer bases, so a vblank callback
 * tags them for the framework's render-only HUD anchors: left-third pieces
 * move to the left wide edge, right-third pieces to the right one, the centre
 * (clock, QTR) and the bottom message bar's pieces are anchored centred. The translucent top band is stretched to
 * both wide edges (patch 0008, Gouraud reveal-edge quad), and the kickoff red /
 * blue side panels behind the weapon columns grow to their wide edge the same
 * way (moving them would open an untinted gap next to the centre panel). Nothing is tagged
 * on the weapon-setup screen (its dialog stays centred) or outside matches.
 * The plugin only reads guest RAM; tags are word-guarded and expire after two
 * frames, so a packet GAME rewrites after tagging simply draws at 4:3.
 * The packet map is shared with the compact-HUD plugin (src/dbz_hud_map.h).
 *
 * Interstitial (docs/widescreen.md): after some match events
 * GAME draws a 2D transition, a blue wipe panel that slides in from the right
 * (one Gouraud quad wider than the 4:3 screen) and then a sponsor card (logo on
 * black). The step-1 gate still classifies those frames as 3D, so the wipe's
 * off-screen part used to show in the right band. While GAME's interstitial
 * flag is set they are presented at native 4:3 (pillarboxed), exactly as on a
 * PS1: framework patch 0011, psx_mod_set_native_scene_predicate. The
 * framework presents each buffer the way it was drawn, so the switch follows
 * GAME's double buffering (the second interstitial starts over a live replay
 * without a black cut). Presentation only; the cull margin stays configured.
 */
#include "dbz_hud_map.h"

#include <stdint.h>

static void dbz_tag_window(uint32_t base, const DbzWindow* win, int32_t width) {
    for (uint32_t off = win->first; off <= win->last; off += DBZ_SLOT_STRIDE) {
        uint32_t tag = base + off;
        DbzBox box;
        if (!dbz_cmd_box(tag + 4u, &box)) {
            psx_mod_counter_add("dbz_ws.hud_skip_op", 1u);
            continue;
        }
        /* Thirds of the packet's centre, in GAME's frame width. The bottom
         * message bar is one centred unit (bar, text, ball): anchored centred. */
        int32_t centre2 = box.x0 + box.x1; /* 2 x centre */
        int edge = 0;
        if (dbz_in_message_bar(&box)) edge = 0;
        else if (3 * centre2 < 2 * width) edge = -1;
        else if (3 * centre2 > 4 * width) edge = 1;
        psx_mod_anchor_hud_primitive(tag, edge);
        psx_mod_counter_add(edge < 0 ? "dbz_ws.hud_left"
                            : edge > 0 ? "dbz_ws.hud_right"
                                       : "dbz_ws.hud_centre", 1u);
    }
}

/* s16 at $gp+0xEA4: 1 from the wipe's first frame to the sponsor card's last
 * (set at 0x80030838 with a 120-frame timer, cleared at 0x80030ACC). */
#define DBZ_INTERSTITIAL_FLAG_ADDR 0x8007CC98u

/* Native 4:3 veto (patch 0011): pure, reads guest RAM only. */
static int dbz_interstitial_scene(void) {
    return psx_mod_read_word(DBZ_GAMEPLAY_STATE_ADDR) == DBZ_GAMEPLAY_STATE_GAME &&
           psx_mod_read_half(DBZ_INTERSTITIAL_FLAG_ADDR) == 1u;
}

static DbzBufferLatch dbz_ws_latch = DBZ_BUFFER_LATCH_INIT;

static void dbz_widescreen_vblank(void) {
    int32_t width = dbz_match_hud_width(&dbz_ws_latch, "dbz_ws.skip_setup",
                                        "dbz_ws.skip_width");
    if (psx_mod_widescreen_view_x_margin() <= 0) return;
    if (!width) return;
    for (unsigned b = 0; b < 2; b++) {
        uint32_t p, h;
        if (!dbz_buffer_taggable(&dbz_ws_latch, b)) {
            psx_mod_counter_add("dbz_ws.skip_menu_buffer", 1u);
            continue;
        }
        if (!dbz_frame_bases(b, &p, &h)) {
            psx_mod_counter_add("dbz_ws.skip_base", 1u);
            continue;
        }
        for (unsigned i = 0; i < DBZ_HUD_WINDOW_COUNT; i++)
            dbz_tag_window(p, &dbz_hud_windows[i], width);
        psx_mod_tag_reveal_edge_quad(h + DBZ_BAND_OFF,
                                     PSX_MOD_REVEAL_EDGE_LEFT |
                                     PSX_MOD_REVEAL_EDGE_RIGHT);
        psx_mod_counter_add("dbz_ws.band", 1u);
    }
    for (unsigned i = 0; i < DBZ_PANEL_COUNT; i++)
        psx_mod_tag_reveal_edge_quad(dbz_panels[i].tag, dbz_panels[i].edges);
}

static void dbz_widescreen_activate(void) {
    (void)psx_mod_set_fixed_display_aspect(16u, 9u);
    psx_mod_set_native_scene_predicate(dbz_interstitial_scene);
}

PSX_MOD_CONSTRUCTOR(dbz_register_widescreen_plugin) {
    (void)psx_mod_register_activation_plugin("dbz.widescreen",
                                             dbz_widescreen_activate);
    (void)psx_mod_register_vblank_plugin("dbz.widescreen",
                                         dbz_widescreen_vblank);
}
