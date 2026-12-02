/* This file is included by Mutter's stage-tests.c in a disposable build tree. */

static void
assert_stage_pixel (ClutterStage    *stage,
                    int              x,
                    int              y,
                    ClutterPaintFlag flags,
                    uint8_t          red,
                    uint8_t          green,
                    uint8_t          blue)
{
  g_autoptr (GError) error = NULL;
  MtkRectangle rect = { x, y, 1, 1 };
  uint8_t pixel[4] = { 0 };

  g_assert_true (clutter_stage_paint_to_buffer (stage, &rect, 1.0f,
                                               pixel, sizeof (pixel),
                                               COGL_PIXEL_FORMAT_RGBA_8888_PRE,
                                               NULL,
                                               flags | CLUTTER_PAINT_FLAG_CLEAR |
                                                 CLUTTER_PAINT_FLAG_NO_CURSORS,
                                               &error));
  g_assert_no_error (error);
  g_assert_cmpint (pixel[0], ==, red);
  g_assert_cmpint (pixel[1], ==, green);
  g_assert_cmpint (pixel[2], ==, blue);
  g_assert_cmpint (pixel[3], ==, 255);
}

static void
meta_test_stage_screencast_exclusion (void)
{
  MetaBackend *backend = meta_context_get_backend (test_context);
  MetaDisplay *display = meta_context_get_display (test_context);
  ClutterActor *stage = meta_backend_get_stage (backend);
  g_autoptr (MetaVirtualMonitor) monitor =
    meta_create_test_monitor (test_context, 320, 240, 60.0f);
  ClutterActor *container = clutter_actor_new ();
  ClutterActor *background = clutter_actor_new ();
  ClutterActor *overlay = clutter_actor_new ();
  ClutterActor *child = clutter_actor_new ();
  ClutterActor *clone;
  ClutterStage *stage_actor = CLUTTER_STAGE (stage);
  ClutterPaintFlag filtered = CLUTTER_PAINT_FLAG_SCREEN_CAST_EXCLUDE;
  gboolean excluded;

  clutter_actor_set_size (container, 320, 240);
  clutter_actor_set_offscreen_redirect (container, CLUTTER_OFFSCREEN_REDIRECT_ALWAYS);
  clutter_actor_add_child (stage, container);
  clutter_actor_set_size (background, 320, 240);
  clutter_actor_set_background_color (background, &COGL_COLOR_INIT (0, 0, 255, 255));
  clutter_actor_add_child (container, background);
  clutter_actor_set_position (overlay, 10, 10);
  clutter_actor_set_size (overlay, 40, 40);
  clutter_actor_set_background_color (overlay, &COGL_COLOR_INIT (255, 0, 0, 255));
  clutter_actor_add_child (container, overlay);
  clutter_actor_set_size (child, 20, 20);
  clutter_actor_set_background_color (child, &COGL_COLOR_INIT (0, 255, 0, 255));
  clutter_actor_add_child (overlay, child);

  clone = clutter_clone_new (child);
  clutter_actor_set_position (clone, 70, 10);
  clutter_actor_set_size (clone, 20, 20);
  clutter_actor_add_child (container, clone);

  clutter_actor_show (stage);
  meta_wait_for_presented (test_context);

  g_assert_false (clutter_actor_get_exclude_from_screencast (overlay));
  assert_stage_pixel (stage_actor, 35, 35, CLUTTER_PAINT_FLAG_NONE, 255, 0, 0);
  assert_stage_pixel (stage_actor, 15, 15, CLUTTER_PAINT_FLAG_NONE, 0, 255, 0);
  assert_stage_pixel (stage_actor, 75, 15, CLUTTER_PAINT_FLAG_NONE, 0, 255, 0);

  g_object_set (overlay, "exclude-from-screencast", TRUE, NULL);
  g_object_get (overlay, "exclude-from-screencast", &excluded, NULL);
  g_assert_true (excluded);
  assert_stage_pixel (stage_actor, 35, 35, filtered, 0, 0, 255);
  assert_stage_pixel (stage_actor, 15, 15, filtered, 0, 0, 255);
  assert_stage_pixel (stage_actor, 75, 15, filtered, 0, 0, 255);

  assert_stage_pixel (stage_actor, 35, 35, CLUTTER_PAINT_FLAG_NONE, 255, 0, 0);
  assert_stage_pixel (stage_actor, 75, 15, CLUTTER_PAINT_FLAG_NONE, 0, 255, 0);
  clutter_actor_set_exclude_from_screencast (overlay, FALSE);
  assert_stage_pixel (stage_actor, 35, 35, filtered, 255, 0, 0);

  g_assert_cmpint (meta_display_get_screencast_cursor_mode (display), ==,
                   META_SCREENCAST_CURSOR_MODE_NORMAL);
  g_object_set (display, "screencast-cursor-mode", META_SCREENCAST_CURSOR_MODE_HIDE,
                "force-freeze-screencast-cursor", TRUE, NULL);
  g_assert_cmpint (meta_display_get_screencast_cursor_mode (display), ==,
                   META_SCREENCAST_CURSOR_MODE_HIDE);
  g_assert_true (meta_display_get_force_freeze_screencast_cursor (display));
  meta_display_set_force_freeze_screencast_cursor (display, FALSE);
  meta_display_set_screencast_cursor_mode (display, META_SCREENCAST_CURSOR_MODE_NORMAL);

  clutter_actor_destroy (container);
}
