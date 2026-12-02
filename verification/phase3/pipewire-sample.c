/* Sample two video crops and cursor metadata from a disposable monitor stream. */
#include <pipewire/pipewire.h>
#include <spa/param/video/format-utils.h>
#include <spa/pod/builder.h>
#include <stdio.h>
#include <stdlib.h>

struct probe {
    struct pw_main_loop *loop;
    struct pw_stream *stream;
    struct spa_video_info_raw format;
    uint32_t cursor_hash;
};

static void
format_changed(void *data, uint32_t id, const struct spa_pod *format)
{
    struct probe *probe = data;
    uint8_t bytes[1024];
    struct spa_pod_builder b = SPA_POD_BUILDER_INIT(bytes, sizeof(bytes));
    const int max_cursor = sizeof(struct spa_meta_cursor) + sizeof(struct spa_meta_bitmap) + 384 * 384 * 4;
    const struct spa_pod *parameters[2];

    if (!format || id != SPA_PARAM_Format)
        return;
    spa_format_video_raw_parse(format, &probe->format);
    parameters[0] = spa_pod_builder_add_object(&b, SPA_TYPE_OBJECT_ParamBuffers, SPA_PARAM_Buffers,
        SPA_PARAM_BUFFERS_buffers, SPA_POD_CHOICE_RANGE_Int(8, 1, 8),
        SPA_PARAM_BUFFERS_dataType, SPA_POD_Int(1 << SPA_DATA_MemFd));
    parameters[1] = spa_pod_builder_add_object(&b, SPA_TYPE_OBJECT_ParamMeta, SPA_PARAM_Meta,
        SPA_PARAM_META_type, SPA_POD_Id(SPA_META_Cursor),
        SPA_PARAM_META_size, SPA_POD_CHOICE_RANGE_Int(max_cursor, 1024, max_cursor));
    pw_stream_update_params(probe->stream, parameters, SPA_N_ELEMENTS(parameters));
}

static uint32_t
crop_hash(const uint8_t *pixels, int stride, int x1, int y1, int x2, int y2)
{
    uint32_t hash = 2166136261u;
    for (int y = y1; y < y2; y++)
        for (int x = x1; x < x2; x++)
            for (int c = 0; c < 3; c++)
                hash = (hash ^ pixels[y * stride + x * 4 + c]) * 16777619u;
    return hash;
}

static void
update_cursor_hash(struct probe *probe, const struct spa_meta *meta,
    const struct spa_meta_cursor *cursor)
{
    if (!cursor || !spa_meta_cursor_is_valid(cursor)) {
        probe->cursor_hash = 0;
        return;
    }
    if (!cursor->bitmap_offset || meta->size < sizeof(struct spa_meta_bitmap) ||
        cursor->bitmap_offset > meta->size - sizeof(struct spa_meta_bitmap))
        return;

    const struct spa_meta_bitmap *bitmap =
        (const void *)((const uint8_t *)cursor + cursor->bitmap_offset);
    const uint32_t room = meta->size - cursor->bitmap_offset;
    if (bitmap->stride <= 0 || bitmap->offset > room ||
        bitmap->size.height > (room - bitmap->offset) / bitmap->stride) {
        probe->cursor_hash = 0;
        return;
    }
    const uint8_t *data = (const uint8_t *)bitmap + bitmap->offset;
    uint32_t hash = 2166136261u;
    hash = (hash ^ (uint32_t)cursor->hotspot.x) * 16777619u;
    hash = (hash ^ (uint32_t)cursor->hotspot.y) * 16777619u;
    hash = (hash ^ bitmap->size.width) * 16777619u;
    for (uint32_t i = 0; i < bitmap->stride * bitmap->size.height; i++)
        hash = (hash ^ data[i]) * 16777619u;
    probe->cursor_hash = hash;
}

static void
sample(void *data)
{
    struct probe *probe = data;
    struct pw_buffer *buffer;
    while ((buffer = pw_stream_dequeue_buffer(probe->stream))) {
        struct spa_buffer *spa = buffer->buffer;
        const struct spa_meta_cursor *cursor = spa_buffer_find_meta_data(spa, SPA_META_Cursor,
            sizeof(*cursor));
        const struct spa_data *frame = &spa->datas[0];
        const bool track_cursor = getenv("STEALTH_HUD_TEST_CURSOR_SHAPE") != NULL;
        int x = -1, y = -1;
        if (cursor && spa_meta_cursor_is_valid(cursor)) {
            x = cursor->position.x;
            y = cursor->position.y;
        }
        if (track_cursor)
            update_cursor_hash(probe, spa_buffer_find_meta(spa, SPA_META_Cursor), cursor);
        if (frame->data && frame->chunk && frame->chunk->stride >= 1024 * 4 &&
            frame->chunk->size >= 768u * (uint32_t)frame->chunk->stride &&
            frame->chunk->offset + frame->chunk->size <= frame->maxsize &&
            probe->format.size.width == 1024 && probe->format.size.height == 768) {
            const uint8_t *pixels = (uint8_t *)frame->data + frame->chunk->offset;
            int stride = frame->chunk->stride;
            const uint8_t *marker = pixels + 703 * stride + 982 * 4;
            const unsigned color = (marker[2] << 16) | (marker[1] << 8) | marker[0];
            printf("%d %d %u %u %u", x, y, crop_hash(pixels, stride, 100, 180, 345, 400),
                crop_hash(pixels, stride, 400, 80, 640, 105),
                crop_hash(pixels, stride, 396, 276, 758, 604));
            if (track_cursor)
                printf(" %u", probe->cursor_hash);
            if (getenv("STEALTH_HUD_TEST_QUICK_UI"))
                printf(" %u", crop_hash(pixels, stride, 628, 150, 1024, 616));
            if (getenv("STEALTH_HUD_TEST_SCREENSHOT_UI"))
                printf(" %u", crop_hash(pixels, stride, 150, 608, 874, 696));
            printf(" %u\n", color);
            fflush(stdout);
        } else if (track_cursor && x >= 0) {
            printf("%d %d 0 0 0 %u -1\n", x, y, probe->cursor_hash);
            fflush(stdout);
        }
        pw_stream_queue_buffer(probe->stream, buffer);
    }
}

static void
stream_state(void *data, enum pw_stream_state old, enum pw_stream_state current, const char *error)
{
    struct probe *probe = data;
    (void)old;
    if (current == PW_STREAM_STATE_ERROR) {
        fprintf(stderr, "%s\n", error);
        pw_main_loop_quit(probe->loop);
    }
}

int
main(int argc, char **argv)
{
    const struct pw_stream_events events = {
        PW_VERSION_STREAM_EVENTS, .param_changed = format_changed,
        .process = sample, .state_changed = stream_state,
    };
    struct probe probe = {0};
    uint8_t bytes[1024];
    struct spa_pod_builder b = SPA_POD_BUILDER_INIT(bytes, sizeof(bytes));
    struct spa_rectangle size = SPA_RECTANGLE(1024, 768);
    struct spa_fraction in = SPA_FRACTION(1, 1), out = SPA_FRACTION(30, 1);
    const struct spa_pod *format;

    if (argc != 2)
        return 2;
    pw_init(&argc, &argv);
    probe.loop = pw_main_loop_new(NULL);
    probe.stream = pw_stream_new_simple(pw_main_loop_get_loop(probe.loop),
        "stealth-hud-phase3-probe", NULL, &events, &probe);
    format = spa_pod_builder_add_object(&b, SPA_TYPE_OBJECT_Format, SPA_PARAM_EnumFormat,
        SPA_FORMAT_mediaType, SPA_POD_Id(SPA_MEDIA_TYPE_video),
        SPA_FORMAT_mediaSubtype, SPA_POD_Id(SPA_MEDIA_SUBTYPE_raw),
        SPA_FORMAT_VIDEO_format, SPA_POD_Id(SPA_VIDEO_FORMAT_BGRx),
        SPA_FORMAT_VIDEO_size, SPA_POD_Rectangle(&size),
        SPA_FORMAT_VIDEO_framerate, SPA_POD_Fraction(&SPA_FRACTION(0, 1)),
        SPA_FORMAT_VIDEO_maxFramerate, SPA_POD_CHOICE_RANGE_Fraction(&out, &in, &out));
    if (pw_stream_connect(probe.stream, PW_DIRECTION_INPUT, strtoul(argv[1], NULL, 10),
            PW_STREAM_FLAG_AUTOCONNECT | PW_STREAM_FLAG_MAP_BUFFERS, &format, 1) < 0)
        return 1;
    pw_main_loop_run(probe.loop);
    pw_stream_destroy(probe.stream);
    pw_main_loop_destroy(probe.loop);
    pw_deinit();
    return 0;
}
