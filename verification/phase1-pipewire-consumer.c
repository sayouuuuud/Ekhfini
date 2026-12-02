/* Included by Mutter's cursor-tests-screen-cast-client.c. */
#include <stdio.h>

Stream *session_record_test_area (Session    *session,
                                        CursorMode  cursor_mode);

static const uint8_t *
get_stream_pixel (Stream *stream,
                  int     x,
                  int     y)
{
  struct spa_data *data = &stream->buffer->buffer->datas[0];

  return (const uint8_t *) data->data + y * data->chunk->stride + x * 4;
}

static gboolean
is_background (const uint8_t *pixel,
               int            blue)
{
  return abs (pixel[0] - blue) <= 3 && pixel[1] <= 3 && pixel[2] <= 3;
}

static gboolean
has_embedded_cursor (Stream *stream,
                     int     x,
                     int     y,
                     int     blue)
{
  for (int dy = -4; dy < 22; dy++)
    for (int dx = -4; dx < 22; dx++)
      {
        if (!is_background (get_stream_pixel (stream, x + dx, y + dy), blue))
          return TRUE;
      }

  return FALSE;
}

static int
test_filtered_capture (const char *kind,
                       const char *mode)
{
  CursorMode cursor_mode = cursor_mode_from_string (mode);
  gboolean area = g_str_equal (kind, "area");
  int origin = area ? 16 : 0;
  const int expected_position[] = { 60, 60, -1, 120, 60, 120 };
  ScreenCast *screen_cast;
  Session *session;
  Stream *stream;

  g_log_writer_default_set_use_stderr (TRUE);
  init_pipewire ();
  screen_cast = screen_cast_new ();
  session = screen_cast_create_session (NULL, screen_cast);
  stream = area ? session_record_test_area (session, cursor_mode)
                : session_record_monitor (session, NULL, cursor_mode);
  session_start (session);

  for (size_t i = 0; i < G_N_ELEMENTS (expected_position); i++)
    {
      const int expected = expected_position[i];
      const int blue = i % 2 ? 210 : 250;
      struct spa_meta_cursor *spa_cursor;

      do
        stream_wait_for_render (stream);
      while (!stream->buffer || !is_background (get_stream_pixel (stream, 1, 1), blue));

      g_assert_true (is_background (get_stream_pixel (stream, 180 - origin, 180 - origin),
                                    blue));
      spa_cursor = spa_buffer_find_meta_data (stream->buffer->buffer,
                                              SPA_META_Cursor, sizeof (*spa_cursor));
      g_assert_nonnull (spa_cursor);
      if (cursor_mode == CURSOR_MODE_METADATA)
        {
          g_assert_cmpint (spa_meta_cursor_is_valid (spa_cursor), ==, expected >= 0);
          if (expected >= 0)
            {
              g_assert_cmpint (spa_cursor->position.x, ==, expected - origin);
              g_assert_cmpint (spa_cursor->position.y, ==, expected - origin);
            }
        }
      else
        {
          g_assert_false (spa_meta_cursor_is_valid (spa_cursor));
          g_assert_cmpint (has_embedded_cursor (stream, 60 - origin, 60 - origin, blue),
                           ==, expected == 60);
          g_assert_cmpint (has_embedded_cursor (stream, 120 - origin, 120 - origin, blue),
                           ==, expected == 120);
        }

      g_debug ("%s/%s passed stage %zu", kind, mode, i);
      if (i + 1 < G_N_ELEMENTS (expected_position))
        {
          g_print ("advance_capture\n");
          fflush (stdout);
        }
    }

  session_stop (session);
  stream_free (stream);
  session_free (session);
  screen_cast_free (screen_cast);
  release_pipewire ();

  return EXIT_SUCCESS;
}
