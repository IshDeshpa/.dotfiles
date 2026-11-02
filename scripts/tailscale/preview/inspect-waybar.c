/* Fixture-only GTK inspection. Build/use instructions are in ../README.md.
 * Emits clicks on the fixture module; refuses to load unless explicitly enabled.
 */
#include <gtk/gtk.h>
#include <stdio.h>
#include <string.h>
static int phase;
static void inspect(GtkWidget *widget, gpointer unused) {
    (void) unused;
    const char *name = gtk_widget_get_name(widget);
    if (GTK_IS_LABEL(widget) && g_str_has_prefix(name, "custom-tailscale-")) {
        const char *text = gtk_label_get_text(GTK_LABEL(widget));
        GtkStyleContext *ctx = gtk_widget_get_style_context(widget);
        GList *classes = gtk_style_context_list_classes(ctx);
        fprintf(stderr, "FIXTURE phase=%d name=%s text=%s tooltip=%d classes=", phase, name, text,
                gtk_widget_get_has_tooltip(widget));
        for (GList *it = classes; it; it = it->next) fprintf(stderr, "%s,", (char *)it->data);
        fprintf(stderr, "\n");
        g_list_free(classes);
        if (!strcmp(name, "custom-tailscale-cycle") && (phase == 1 || phase == 2)) {
            GtkWidget *parent = gtk_widget_get_parent(widget);
            while (parent && !GTK_IS_EVENT_BOX(parent)) parent = gtk_widget_get_parent(parent);
            if (parent) {
                fprintf(stderr, "FIXTURE eventbox-tooltip=%d\n", gtk_widget_get_has_tooltip(parent));
                GdkEvent *event = gdk_event_new(GDK_BUTTON_PRESS);
                event->button.window = g_object_ref(gtk_widget_get_window(parent));
                event->button.send_event = TRUE;
                event->button.button = phase == 1 ? 1 : 3;
                gboolean handled = FALSE;
                g_signal_emit_by_name(parent, "button-press-event", event, &handled);
                fprintf(stderr, "FIXTURE button=%u handled=%d\n", event->button.button, handled);
                gdk_event_free(event);
            }
        }
    }
    if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), inspect, NULL);
}
static gboolean tick(gpointer unused) {
    (void) unused;
    phase++;
    GList *windows = gtk_window_list_toplevels();
    for (GList *it = windows; it; it = it->next) inspect(it->data, NULL);
    g_list_free(windows);
    return phase < 8;
}
__attribute__((constructor)) static void init(void) {
    if (g_strcmp0(g_getenv("TAILSCALE_FIXTURE_INSPECT"), "1") == 0)
        g_timeout_add_seconds(2, tick, NULL);
}
