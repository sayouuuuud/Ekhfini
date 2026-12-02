/* Included by Mutter's remote-desktop-utils.c. */

Stream *
session_record_test_area (Session    *session,
                         CursorMode  cursor_mode)
{
  GVariantBuilder properties = G_VARIANT_BUILDER_INIT (G_VARIANT_TYPE_VARDICT);
  g_autoptr (GError) error = NULL;
  g_autofree char *stream_path = NULL;

  g_variant_builder_add (&properties, "{sv}", "cursor-mode",
                         g_variant_new_uint32 (cursor_mode));
  if (!meta_dbus_screen_cast_session_call_record_area_sync (
        session->screen_cast_session_proxy,
        16, 16, 288, 208,
        g_variant_builder_end (&properties),
        &stream_path, NULL, &error))
    g_error ("Failed to create area stream: %s", error->message);

  return stream_new_monitor (stream_path, cursor_mode);
}
