/* Included by Mutter's window-created-tests.c in a disposable build tree. */
#include "clutter/clutter-mutter.h"

static MetaWindow *
wait_for_capture_window (MetaTestClient *client,
                         const char     *id)
{
  MetaWindow *window;

  while (!(window = meta_test_client_find_window (client, id, NULL)))
    g_main_context_iteration (NULL, TRUE);

  meta_wait_for_window_shown (window);
  return window;
}

static void
test_screencast_window_transients (void)
{
  g_autoptr (GError) error = NULL;
  MetaTestClient *client;
  MetaWindow *parent, *child, *grandchild;
  ClutterActor *child_actor, *grandchild_actor;

  client = meta_test_client_new (test_context, "screencast-transients",
                                  META_WINDOW_CLIENT_TYPE_WAYLAND, &error);
  g_assert_no_error (error);

  meta_test_client_run (client,
                        "create parent\n"
                        "show parent\n"
                        "create child\n"
                        "set_parent child parent\n"
                        "show child\n"
                        "create grandchild\n"
                        "set_parent grandchild child\n"
                        "show grandchild\n");

  parent = wait_for_capture_window (client, "parent");
  child = wait_for_capture_window (client, "child");
  grandchild = wait_for_capture_window (client, "grandchild");
  child_actor = CLUTTER_ACTOR (meta_window_get_compositor_private (child));
  grandchild_actor = CLUTTER_ACTOR (meta_window_get_compositor_private (grandchild));

  g_assert_true (meta_window_get_transient_for (child) == parent);
  g_assert_true (meta_window_get_transient_for (grandchild) == child);
  g_assert_false (meta_window_get_exclude_from_screencast (parent));
  g_assert_false (clutter_actor_is_excluded_from_screencast (grandchild_actor));

  g_object_set (parent, "exclude-from-screencast", TRUE, NULL);
  g_assert_true (meta_window_get_exclude_from_screencast (parent));
  g_assert_true (clutter_actor_is_excluded_from_screencast (child_actor));
  g_assert_false (meta_window_get_exclude_from_screencast (grandchild));
  g_assert_true (clutter_actor_is_excluded_from_screencast (grandchild_actor));

  meta_window_set_exclude_from_screencast (parent, FALSE);
  g_assert_false (clutter_actor_is_excluded_from_screencast (child_actor));
  g_assert_false (clutter_actor_is_excluded_from_screencast (grandchild_actor));

  g_object_add_weak_pointer (G_OBJECT (parent), (gpointer *) &parent);
  meta_test_client_destroy (client);
  while (parent)
    g_main_context_iteration (NULL, TRUE);
}
