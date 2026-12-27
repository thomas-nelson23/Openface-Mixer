/*
 * A stand-in for an interface's PipeWire device, for tests/test_recorder_audio.py: a node with
 * COUNT output ports named PREFIX_AUX0, PREFIX_AUX1, ... Port n plays the constant (n + 1) / 64.
 *
 * With "noise", port n plays 24-bit noise over the full range instead: entry (frame + 1000 n) of
 * a table of 65536 (test_recorder_audio.py makes the same one).
 *
 *   fake_interface NODE_NAME PREFIX COUNT [noise]
 */
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <pipewire/filter.h>
#include <pipewire/pipewire.h>

#define MAX_PORTS 64

static struct pw_main_loop *loop;
static void *ports[MAX_PORTS];
static int count;
static bool noise;
static float table[65536];
static uint32_t played;

static void on_process(void *data, struct spa_io_position *position)
{
	uint32_t frames = position->clock.duration;
	for (int i = 0; i < count; i++) {
		float *out = pw_filter_get_dsp_buffer(ports[i], frames);
		for (uint32_t f = 0; out && f < frames; f++)
			out[f] = noise ? table[(played + f + 1000 * (uint32_t)i) & 0xffff]
				       : (float)(i + 1) / 64.0f;
	}
	played += frames;
}

static const struct pw_filter_events events = {
	PW_VERSION_FILTER_EVENTS,
	.process = on_process,
};

static void on_signal(void *data, int signal_number)
{
	pw_main_loop_quit(loop);
}

int main(int argc, char *argv[])
{
	if (argc < 4 || (count = atoi(argv[3])) < 1 || count > MAX_PORTS)
		return 64;
	noise = argc > 4 && strcmp(argv[4], "noise") == 0;
	uint32_t x = 1;
	for (int i = 0; i < 65536; i++) {
		x = x * 1664525u + 1013904223u;
		table[i] = (float)((int32_t)x >> 8) / 8388608.0f;       /* as PipeWire makes them */
	}
	pw_init(NULL, NULL);
	loop = pw_main_loop_new(NULL);
	pw_loop_add_signal(pw_main_loop_get_loop(loop), SIGTERM, on_signal, NULL);
	pw_loop_add_signal(pw_main_loop_get_loop(loop), SIGINT, on_signal, NULL);
	struct pw_filter *filter = pw_filter_new_simple(pw_main_loop_get_loop(loop), argv[1],
			pw_properties_new(PW_KEY_NODE_NAME, argv[1], PW_KEY_MEDIA_TYPE, "Audio",
					  PW_KEY_MEDIA_CATEGORY, "Filter", PW_KEY_MEDIA_ROLE, "DSP",
					  PW_KEY_NODE_AUTOCONNECT, "false", NULL),
			&events, NULL);
	if (filter == NULL)
		return 1;
	for (int i = 0; i < count; i++) {
		char name[48];
		snprintf(name, sizeof(name), "%s_AUX%d", argv[2], i);
		ports[i] = pw_filter_add_port(filter, PW_DIRECTION_OUTPUT,
				PW_FILTER_PORT_FLAG_MAP_BUFFERS, 1,
				pw_properties_new(PW_KEY_FORMAT_DSP, "32 bit float mono audio",
						  PW_KEY_PORT_NAME, name, NULL), NULL, 0);
	}
	if (pw_filter_connect(filter, PW_FILTER_FLAG_RT_PROCESS, NULL, 0) < 0)
		return 1;
	puts("ready");
	fflush(stdout);
	pw_main_loop_run(loop);
	pw_filter_destroy(filter);
	pw_main_loop_destroy(loop);
	return 0;
}
