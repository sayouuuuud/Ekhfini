/* Included by Mutter's native-screen-cast.c in a disposable build tree. */
#include "backends/meta-backend-private.h"
#include "meta/display.h"

static ClutterActor *capture_background;
static ClutterVirtualInputDevice *capture_pointer;
static unsigned int capture_step;

static void
move_capture_pointer (float x,
                      float y)
{
  clutter_virtual_input_device_notify_absolute_motion (capture_pointer,
                                                       g_get_monotonic_time (),
                                                       x, y);
  meta_flush_input (test_context);
}

static void
advance_capture (gpointer user_data)
{
  MetaDisplay *display = meta_context_get_display (test_context);
  unsigned int blue;

  capture_step++;
  switch (capture_step)
    {
    case 1:
      move_capture_pointer (120, 120);
      break;
    case 2:
      meta_display_set_screencast_cursor_mode (display, META_SCREENCAST_CURSOR_MODE_HIDE);
      break;
    case 3:
      meta_display_set_screencast_cursor_mode (display, META_SCREENCAST_CURSOR_MODE_NORMAL);
      break;
    case 4:
      move_capture_pointer (60, 60);
      meta_display_set_force_freeze_screencast_cursor (display, TRUE);
      move_capture_pointer (120, 120);
      break;
    case 5:
      meta_display_set_force_freeze_screencast_cursor (display, FALSE);
      break;
    default:
      g_assert_not_reached ();
    }

  blue = capture_step % 2 ? 210 : 250;
  clutter_actor_set_background_color (capture_background, &COGL_COLOR_INIT (0, 0, blue, 255));
}

static void
run_filtered_capture (const char *kind,
                      const char *cursor_mode)
{
  MetaBackend *backend = meta_context_get_backend (test_context);
  MetaDisplay *display = meta_context_get_display (test_context);
  ClutterActor *stage = meta_backend_get_stage (backend);
  ClutterSeat *seat = meta_backend_get_default_seat (backend);
  g_autoptr (MetaVirtualMonitor) monitor =
    meta_create_test_monitor (test_context, 320, 240, 60.0f);
  ClutterActor *overlay = clutter_actor_new ();
  g_autoptr (GSubprocess) subprocess = NULL;
  g_autoptr (GDataInputStream) client_stdout = NULL;
  g_autoptr (GCancellable) cancellable = g_cancellable_new ();

  capture_step = 0;
  capture_pointer = clutter_seat_create_virtual_device (seat, CLUTTER_POINTER_DEVICE);
  capture_background = clutter_actor_new ();
  clutter_actor_set_size (capture_background, 320, 240);
  clutter_actor_set_background_color (capture_background, &COGL_COLOR_INIT (0, 0, 250, 255));
  clutter_actor_add_child (stage, capture_background);

  clutter_actor_set_position (overlay, 100, 100);
  clutter_actor_set_size (overlay, 100, 100);
  clutter_actor_set_background_color (overlay, &COGL_COLOR_INIT (250, 0, 0, 255));
  clutter_actor_set_exclude_from_screencast (overlay, TRUE);
  clutter_actor_add_child (stage, overlay);

  /* A transparent, non-reactive actor above the overlay must pass through. */
  ClutterActor *container = clutter_actor_new ();
  clutter_actor_set_size (container, 320, 240);
  clutter_actor_add_child (stage, container);

  meta_display_set_screencast_cursor_mode (display, META_SCREENCAST_CURSOR_MODE_FREEZE);
  move_capture_pointer (60, 60);
  meta_wait_for_presented (test_context);

  subprocess = meta_launch_test_executable (G_SUBPROCESS_FLAGS_STDOUT_PIPE,
                                            "mutter-cursor-tests-screen-cast-client",
                                            "--phase1", kind, cursor_mode, NULL);
  client_stdout = g_data_input_stream_new (g_subprocess_get_stdout_pipe (subprocess));
  read_line_async (client_stdout, cancellable);
  meta_wait_test_process (subprocess);
  g_cancellable_cancel (cancellable);

  g_assert_cmpuint (capture_step, ==, 5);
  clutter_actor_destroy (overlay);
  clutter_actor_destroy (container);
  clutter_actor_destroy (capture_background);
  g_clear_object (&capture_pointer);
}

static void
meta_test_screen_cast_filtered (void)
{
  run_filtered_capture ("monitor", "metadata");
  run_filtered_capture ("area", "metadata");
  run_filtered_capture ("monitor", "embedded");
  run_filtered_capture ("area", "embedded");
}
