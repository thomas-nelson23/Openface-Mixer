/*
 * openface-mixer-recorder: records chosen channels of the interface to WAV or FLAC files, one
 * file per track (mono or stereo, 24 bit, at the interface's sample rate).
 *
 * It is a program of its own, started by the GUI for one take: nothing it does (a slow disk, a
 * full one, a crash) can reach the engine or the interface's mix. It takes the audio from
 * PipeWire: the interface's capture ports for inputs, and the monitor ports of its playback
 * device for playback channels (what programs play, before the interface's mixer).
 *
 *   openface-mixer-recorder --capture-node NAME --playback-node NAME --dir DIR
 *       --track in:3:Kick.wav --track in:4,5:OH.wav --track play:0,1:DAW.wav [--stdin]
 *
 * Channels are the driver's PCM channels, from 0 (PipeWire's capture_AUXn and monitor_AUXn).
 * DIR must exist; a file that is already there is never overwritten. A file's name chooses its
 * format: .flac is FLAC (lossless, smaller files, no 4 GB limit), anything else WAV. FLAC
 * needs a build with libFLAC (make finds it) and the library itself; `openface-mixer-recorder
 * --formats` prints the formats that can be written here ("wav flac" or "wav").
 *
 * It says what happens on stdout, one line each:
 *   missing in:3 play:0      these channels are not in PipeWire; nothing was recorded (exit 2)
 *   started RATE             the files are open and audio is being written
 *   status FRAMES BYTES LOST twice a second: frames per track, bytes on disk, frames left out
 *   stopped REASON FRAMES LOST   the files are complete (exit 0), unless REASON is disk-full or
 *                            write-error: then they hold what could still be written
 * REASON is user, disk-full, rate-changed, size-limit, write-error, device-gone or
 * pipewire-gone. It stops on SIGINT or SIGTERM and, with --stdin, when its standard input
 * closes or reads "stop": the GUI going away ends the take cleanly.
 *
 * The same program is the true-peak meter, which needs the audio itself: the interface reports
 * sample peaks. It writes no files then:
 *
 *   openface-mixer-recorder --capture-node NAME --playback-node NAME
 *       --meter in:0-33 --meter play:0-33 [--stdin]
 *
 *   missing in:33            as above, but the other channels are metered all the same
 *   started RATE             audio is arriving
 *   levels L0 L1 ...         50 times a second: every channel's true peak since the last line
 *                            (linear, 1 = full scale), in the order of the --meter arguments.
 *                            It is the level at the interface: the volume PipeWire applies to
 *                            the device is taken into account. A channel reads 0 for a moment
 *                            after the start and after that volume changed
 *
 * The audio thread only copies samples into a ring buffer; a writer thread turns them into
 * 24-bit samples and writes (for FLAC, encodes) them. Every file's header gets the length so far
 * every second, so a take that is cut off (a crash, kill -9) still opens, short by at most
 * about that second.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/statvfs.h>
#include <time.h>
#include <unistd.h>

#include <pipewire/filter.h>
#include <pipewire/pipewire.h>
#include <spa/param/props.h>
#include <spa/pod/iter.h>
#include <spa/utils/ringbuffer.h>

#include "true_peak.h"

#ifdef HAVE_FLAC
#include <FLAC/stream_encoder.h>
#endif

#define MAX_CHANNELS 192
#define MAX_TRACKS   MAX_CHANNELS
#define MAX_OBJ      8192
#define RING_FRAMES  131072u              /* 2.7 s at 48 kHz, 0.68 s at 192 kHz */
#define METER_FRAMES 16384u              /* when metering: two of PipeWire's longest cycles */
#define WAV_HEADER   44
#define WAV_LIMIT    0xFFF00000u          /* data bytes a WAV file can hold, less a margin */
#define FLAC_LEVEL   5                    /* the flac program's default */
#define DISK_RESERVE (64ull << 20)        /* stop before the disk is completely full */
#define FIND_TICKS   30                   /* 3 s for the interface's ports to show */

enum { STOP_NONE, STOP_USER, STOP_DISK, STOP_RATE, STOP_SIZE, STOP_WRITE, STOP_DEVICE, STOP_PW };
static const char *const stop_names[] = {
	"", "user", "disk-full", "rate-changed", "size-limit", "write-error", "device-gone",
	"pipewire-gone",
};

struct track {
	bool playback;
	int channels;                 /* 1 or 2 */
	int pcm[2];
	int first;                    /* its first channel's place in a frame of the ring */
	char file[256];
	int fd;
	uint32_t data_bytes;          /* WAV */
	bool flac;
#ifdef HAVE_FLAC
	FLAC__StreamEncoder *encoder;
#endif
	uint32_t rate;
	uint64_t flac_at, flac_bytes; /* where the encoder writes next, and the file's size */
	uint64_t flac_frames;         /* in the file, without the block being filled */
	int error;                    /* errno of the FLAC write that failed */
};

struct obj {
	uint32_t id;
	int type;                     /* 1 node, 2 port, 3 link */
	uint32_t node_id;
	bool dir_out;
	uint32_t out_port, in_port;
	char name[160];
};

/* --meter: one of the interface's nodes, watched for the volume PipeWire applies to its audio */
struct volume {
	struct rec *rec;
	bool playback;
	struct pw_proxy *node;
	struct spa_hook listener;
	bool routes;                  /* its volume is set through the sound card's routes */
	bool monitor;                 /* its monitor ports have the volume applied already */
};

struct rec {
	struct pw_main_loop *loop;
	struct pw_context *context;
	struct pw_core *core;
	struct pw_registry *registry;
	struct spa_hook core_listener, registry_listener, filter_listener;
	struct pw_filter *filter;
	struct spa_source *stop_event, *timer;
	char node_name[64];
	const char *capture_node, *playback_node, *dir;

	struct track tracks[MAX_TRACKS];
	int n_tracks, n_channels;
	bool meter;                   /* --meter: levels on stdout, no files */
	int n_links;                  /* channels that are in PipeWire (all of them for a take) */
	struct volume volumes[2];     /* metering: the capture and the playback node */
	_Atomic float gain[MAX_CHANNELS];     /* metering: from PipeWire's level to the interface's */
	atomic_uint gain_serial;      /* counts the changes of gain */
	atomic_uint quantum;          /* metering: frames in the last cycle */
	void *ports[MAX_CHANNELS];
	uint32_t in_port_id[MAX_CHANNELS], out_port_id[MAX_CHANNELS];
	struct pw_proxy *links[MAX_CHANNELS];

	struct obj objs[MAX_OBJ];
	int n_objs;
	int ticks;
	bool linking;                 /* the links were asked for */

	/* audio thread -> writer thread */
	struct spa_ringbuffer ring;
	float *ring_data;
	uint32_t ring_size;           /* in floats, a power of two */
	atomic_bool capturing;        /* every link is there: frames go into the ring */
	atomic_uint rate;             /* 0 until the first cycle */
	atomic_ullong lost;           /* frames that found the ring full */
	atomic_int stop;              /* STOP_*: the first reason wins */
	atomic_bool writer_quit;

	pthread_t writer;
	bool writer_started;
	uint64_t frames;              /* written, per track */
};

/* ---------- stopping ---------- */

/* From any thread: note why and wake the main loop. */
static void request_stop(struct rec *r, int reason)
{
	int none = STOP_NONE;
	atomic_compare_exchange_strong(&r->stop, &none, reason);
	pw_loop_signal_event(pw_main_loop_get_loop(r->loop), r->stop_event);
}

static void on_stop_event(void *data, uint64_t count)
{
	struct rec *r = data;
	pw_main_loop_quit(r->loop);
}

static void on_signal(void *data, int signal_number)
{
	request_stop(data, STOP_USER);
}

static void on_stdin(void *data, int fd, uint32_t mask)
{
	char buf[64];
	ssize_t n = read(fd, buf, sizeof(buf));
	if (n <= 0 || memmem(buf, (size_t)n, "stop", 4) != NULL)
		request_stop(data, STOP_USER);
}

/* ---------- WAV files ---------- */

static void put16(uint8_t *p, uint32_t v) { p[0] = v & 0xff; p[1] = (v >> 8) & 0xff; }
static void put32(uint8_t *p, uint32_t v) { put16(p, v & 0xffff); put16(p + 2, v >> 16); }

static void wav_header(uint8_t h[WAV_HEADER], int channels, uint32_t rate, uint32_t data_bytes)
{
	memcpy(h, "RIFF", 4);
	put32(h + 4, 36 + data_bytes);
	memcpy(h + 8, "WAVEfmt ", 8);
	put32(h + 16, 16);
	put16(h + 20, 1);                               /* PCM */
	put16(h + 22, (uint32_t)channels);
	put32(h + 24, rate);
	put32(h + 28, rate * (uint32_t)channels * 3);
	put16(h + 32, (uint32_t)channels * 3);
	put16(h + 34, 24);
	memcpy(h + 36, "data", 4);
	put32(h + 40, data_bytes);
}

static bool write_all(int fd, const uint8_t *buf, size_t len)
{
	while (len > 0) {
		ssize_t n = write(fd, buf, len);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return false;
		}
		buf += n;
		len -= (size_t)n;
	}
	return true;
}

static bool wav_sizes(struct track *t, uint32_t rate)
{
	uint8_t h[WAV_HEADER];
	wav_header(h, t->channels, rate, t->data_bytes);
	return pwrite(t->fd, h, sizeof(h), 0) == (ssize_t)sizeof(h);
}

/* ---------- FLAC files ---------- */

/* libFLAC is loaded when a take or --formats asks for it, not linked: should a system upgrade
 * replace the version this was built with, WAV recording goes on and only FLAC is gone until the
 * next build. */
#ifdef HAVE_FLAC
#define FLAC_CALLS(X) X(new) X(delete) X(set_channels) X(set_bits_per_sample) X(set_sample_rate) \
	X(set_compression_level) X(init_stream) X(process_interleaved) X(finish)
static struct {
#define X(name) __typeof__(FLAC__stream_encoder_##name) *name;
	FLAC_CALLS(X)
#undef X
} flac;

static bool flac_load(void)
{
	static void *lib;
	char name[32];
	if (lib)
		return true;
	/* the library's own version number, as libtool makes it on Linux */
	snprintf(name, sizeof(name), "libFLAC.so.%d", FLAC_API_VERSION_CURRENT - FLAC_API_VERSION_AGE);
	void *found = dlopen(name, RTLD_NOW | RTLD_LOCAL);
	if (found == NULL)
		return false;
#define X(name) \
	if ((*(void **)&flac.name = dlsym(found, "FLAC__stream_encoder_" #name)) == NULL) { \
		dlclose(found); \
		return false; \
	}
	FLAC_CALLS(X)
#undef X
	lib = found;
	return true;
}

/* The encoder hands over whole blocks, so the file always ends with one, whenever the recorder
 * is cut off. A block that doesn't fit is taken back out. */
static FLAC__StreamEncoderWriteStatus flac_on_write(const FLAC__StreamEncoder *encoder,
		const FLAC__byte buffer[], size_t bytes, uint32_t samples, uint32_t frame, void *data)
{
	struct track *t = data;
	if (!write_all(t->fd, buffer, bytes)) {
		t->error = errno;
		if (ftruncate(t->fd, (off_t)t->flac_bytes) != 0)
			fprintf(stderr, "openface-mixer-recorder: %s: %s\n", t->file, strerror(errno));
		return FLAC__STREAM_ENCODER_WRITE_STATUS_FATAL_ERROR;
	}
	t->flac_at += bytes;
	if (t->flac_at > t->flac_bytes)
		t->flac_bytes = t->flac_at;
	t->flac_frames += samples;
	return FLAC__STREAM_ENCODER_WRITE_STATUS_OK;
}

/* The encoder goes back to the header at the end, for the length and the checksum. */
static FLAC__StreamEncoderSeekStatus flac_on_seek(const FLAC__StreamEncoder *encoder,
		FLAC__uint64 offset, void *data)
{
	struct track *t = data;
	if (lseek(t->fd, (off_t)offset, SEEK_SET) < 0) {
		t->error = errno;
		return FLAC__STREAM_ENCODER_SEEK_STATUS_ERROR;
	}
	t->flac_at = offset;
	return FLAC__STREAM_ENCODER_SEEK_STATUS_OK;
}

/* libFLAC takes no seek callback without this one. */
static FLAC__StreamEncoderTellStatus flac_on_tell(const FLAC__StreamEncoder *encoder,
		FLAC__uint64 *offset, void *data)
{
	*offset = ((const struct track *)data)->flac_at;
	return FLAC__STREAM_ENCODER_TELL_STATUS_OK;
}

static bool flac_open(struct track *t, uint32_t rate)
{
	t->encoder = flac.new();
	if (t->encoder == NULL)
		return false;
	t->rate = rate;
	flac.set_channels(t->encoder, (uint32_t)t->channels);
	flac.set_bits_per_sample(t->encoder, 24);
	flac.set_sample_rate(t->encoder, rate);
	flac.set_compression_level(t->encoder, FLAC_LEVEL);
	return flac.init_stream(t->encoder, flac_on_write, flac_on_seek, flac_on_tell, NULL, t) ==
	       FLAC__STREAM_ENCODER_INIT_STATUS_OK;
}

static bool flac_write(struct track *t, const int32_t *samples, uint32_t frames)
{
	return flac.process_interleaved(t->encoder, samples, frames);
}

/* Writes the length so far into the header (the encoder does it only at the end), without which
 * many programs refuse the file: STREAMINFO's sample rate (20 bits), channels - 1 (3), bits per
 * sample - 1 (5) and length in frames (36), 18 bytes into the file. */
static bool flac_length(struct track *t)
{
	uint64_t v = (uint64_t)t->rate << 44 | (uint64_t)(t->channels - 1) << 41 |
		     (uint64_t)(24 - 1) << 36 | (t->flac_frames & 0xFFFFFFFFFull);
	uint8_t h[8];
	if (t->flac_frames == 0)
		return true;            /* nothing yet, or the encoder never started */
	for (int i = 0; i < 8; i++)
		h[i] = (uint8_t)(v >> (56 - 8 * i));
	return pwrite(t->fd, h, sizeof(h), 18) == (ssize_t)sizeof(h);
}

/* Writes the last block and the stream's length and checksum. If that fails, the header gets the
 * length of what did reach the file, so that much opens. */
static bool flac_close(struct track *t)
{
	if (t->encoder == NULL)
		return true;
	bool ok = flac.finish(t->encoder) && t->error == 0;
	flac.delete(t->encoder);
	t->encoder = NULL;
	if (!ok) {
		if (t->error == 0)
			t->error = EIO;
		flac_length(t);
	}
	return ok;
}
#else
static bool flac_load(void) { return false; }
static bool flac_open(struct track *t, uint32_t rate) { return false; }
static bool flac_write(struct track *t, const int32_t *samples, uint32_t frames) { return false; }
static bool flac_length(struct track *t) { return true; }
static bool flac_close(struct track *t) { return true; }
#endif

static bool open_files(struct rec *r, uint32_t rate)
{
	for (int i = 0; i < r->n_tracks; i++) {
		struct track *t = &r->tracks[i];
		char path[4096];
		uint8_t h[WAV_HEADER];
		snprintf(path, sizeof(path), "%s/%s", r->dir, t->file);
		t->fd = open(path, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0644);
		if (t->fd < 0) {
			fprintf(stderr, "openface-mixer-recorder: %s: %s\n", path, strerror(errno));
			return false;
		}
		if (t->flac) {
			if (!flac_open(t, rate)) {
				fprintf(stderr, "openface-mixer-recorder: %s: no FLAC encoder\n", path);
				return false;
			}
			continue;
		}
		wav_header(h, t->channels, rate, 0);
		if (!write_all(t->fd, h, sizeof(h)))
			return false;
	}
	return true;
}

static bool disk_low(const struct rec *r)
{
	struct statvfs v;
	return statvfs(r->dir, &v) == 0 && (uint64_t)v.f_bavail * v.f_frsize < DISK_RESERVE;
}

/* The STOP_* reason for a write that failed with errno `error`. */
static int write_failure(int error)
{
	return error == ENOSPC || error == EDQUOT ? STOP_DISK : STOP_WRITE;
}

/* Bytes on disk, all files. */
static uint64_t total_bytes(const struct rec *r)
{
	uint64_t bytes = 0;
	for (int i = 0; i < r->n_tracks; i++) {
		const struct track *t = &r->tracks[i];
		bytes += t->flac ? t->flac_bytes : (uint64_t)WAV_HEADER + t->data_bytes;
	}
	return bytes;
}

/* PipeWire makes floats of the interface's 24-bit samples by dividing by 2^23; this is the way
 * back, so a file holds the very samples the interface sent. */
static inline int32_t sample24(float x)
{
	if (!(x > -1.0f))
		x = -1.0f;              /* also catches NaN */
	else if (x > 1.0f)
		x = 1.0f;
	int32_t v = (int32_t)lrintf(x * 8388608.0f);
	return v > 8388607 ? 8388607 : v;
}

static inline void put24(uint8_t *p, float x)
{
	int32_t v = sample24(x);
	p[0] = (uint8_t)(v & 0xff);
	p[1] = (uint8_t)((v >> 8) & 0xff);
	p[2] = (uint8_t)((v >> 16) & 0xff);
}

/* Writes `frames` frames from the ring (interleaved floats, all channels) to the track files.
 * `out` has room for a stereo track's frames as 32-bit samples. Returns a STOP_* reason or
 * STOP_NONE. */
static int write_frames(struct rec *r, const float *in, uint32_t frames, uint8_t *out)
{
	for (int i = 0; i < r->n_tracks; i++) {
		struct track *t = &r->tracks[i];
		if (t->flac) {
			int32_t *s = (int32_t *)out;
			for (uint32_t f = 0; f < frames; f++) {
				const float *frame = in + (size_t)f * (size_t)r->n_channels + t->first;
				for (int c = 0; c < t->channels; c++)
					*s++ = sample24(frame[c]);
			}
			if (!flac_write(t, (const int32_t *)out, frames))
				return write_failure(t->error);
			continue;
		}
		size_t bytes = (size_t)frames * (size_t)t->channels * 3;
		if ((uint64_t)t->data_bytes + bytes > WAV_LIMIT)
			return STOP_SIZE;
		uint8_t *p = out;
		for (uint32_t f = 0; f < frames; f++) {
			const float *frame = in + (size_t)f * (size_t)r->n_channels + t->first;
			for (int c = 0; c < t->channels; c++, p += 3)
				put24(p, frame[c]);
		}
		if (!write_all(t->fd, out, bytes))
			return write_failure(errno);
		t->data_bytes += (uint32_t)bytes;
	}
	r->frames += frames;
	return STOP_NONE;
}

/* Completes every file, and only then waits for the disk: if the recorder is killed during that
 * wait (the GUI gives it five seconds when it quits), no file is left unfinished. A failure here
 * becomes the reason the take ended, so it is never reported as complete. */
static void close_files(struct rec *r, uint32_t rate)
{
	int failure = STOP_NONE;
	for (int i = 0; i < r->n_tracks; i++) {
		struct track *t = &r->tracks[i];
		if (t->fd < 0)
			continue;
		if (t->flac ? !flac_close(t) : rate && !wav_sizes(t, rate))
			failure = write_failure(t->flac ? t->error : errno);
	}
	for (int i = 0; i < r->n_tracks; i++) {
		struct track *t = &r->tracks[i];
		if (t->fd < 0)
			continue;
		/* EINVAL and ENOTSUP: a file system that has no fsync */
		if (fsync(t->fd) != 0 && errno != EINVAL && errno != ENOTSUP)
			failure = write_failure(errno);
		close(t->fd);
	}
	int reason = atomic_load(&r->stop);
	if (failure != STOP_NONE && reason != STOP_DISK && reason != STOP_WRITE)
		atomic_store(&r->stop, failure);
}

static void *writer_main(void *data)
{
	struct rec *r = data;
	const uint32_t chunk = 4096;                    /* frames per write */
	float *in = malloc((size_t)chunk * (size_t)r->n_channels * sizeof(float));
	uint8_t *out = malloc((size_t)chunk * 2 * sizeof(int32_t));
	uint32_t rate = 0;
	bool failed = in == NULL || out == NULL;
	int since_status = 0, since_sizes = 0;

	if (failed)
		request_stop(r, STOP_WRITE);
	for (;;) {
		bool quit = atomic_load(&r->writer_quit);
		uint32_t index;
		int32_t avail = spa_ringbuffer_get_read_index(&r->ring, &index);
		uint32_t frames = avail > 0 ? (uint32_t)avail / (uint32_t)r->n_channels : 0;

		if (rate == 0 && frames > 0 && !failed) {
			rate = atomic_load(&r->rate);
			if (!open_files(r, rate)) {
				failed = true;
				request_stop(r, STOP_WRITE);
			} else {
				printf("started %u\n", rate);
				fflush(stdout);
			}
		}
		while (frames > 0) {
			uint32_t n = frames < chunk ? frames : chunk;
			uint32_t floats = n * (uint32_t)r->n_channels;
			spa_ringbuffer_read_data(&r->ring, r->ring_data, r->ring_size * sizeof(float),
						 (index & (r->ring_size - 1)) * sizeof(float),
						 in, floats * sizeof(float));
			index += floats;
			spa_ringbuffer_read_update(&r->ring, (int32_t)index);
			frames -= n;
			if (failed)
				continue;       /* keep the ring empty; nothing more is written */
			int reason = write_frames(r, in, n, out);
			if (reason != STOP_NONE) {
				failed = true;
				request_stop(r, reason);
			}
		}
		if (quit)
			break;
		if (rate && !failed && ++since_sizes >= 50) {   /* once a second */
			since_sizes = 0;
			for (int i = 0; i < r->n_tracks; i++) {
				if (r->tracks[i].flac)
					flac_length(&r->tracks[i]);
				else
					wav_sizes(&r->tracks[i], rate);
			}
			if (disk_low(r)) {
				failed = true;
				request_stop(r, STOP_DISK);
			}
		}
		if (rate && ++since_status >= 25) {
			since_status = 0;
			printf("status %llu %llu %llu\n", (unsigned long long)r->frames,
			       (unsigned long long)total_bytes(r),
			       (unsigned long long)atomic_load(&r->lost));
			fflush(stdout);
		}
		struct timespec ts = { 0, 20 * 1000 * 1000 };
		nanosleep(&ts, NULL);
	}
	close_files(r, rate);
	free(in);
	free(out);
	return NULL;
}

/* ---------- true-peak meter ---------- */

/* In place of writer_main(): the audio in the ring becomes "levels" lines. */
static void *meter_main(void *data)
{
	struct rec *r = data;
	const uint32_t channels = (uint32_t)r->n_channels, floats = TP_BLOCK * channels;
	struct true_peak *state = calloc(channels, sizeof(*state));
	float *in = malloc(floats * sizeof(float));
	float levels[MAX_CHANNELS] = { 0 };
	bool started = false;
	int oversample = 4;
	unsigned int serial = 0;
	unsigned long long lost = 0;
	uint32_t settle = 0;            /* frames still to pass before levels count */

	if (state == NULL || in == NULL)
		request_stop(r, STOP_WRITE);
	tp_init();
	while (state && in && !atomic_load(&r->writer_quit)) {
		uint32_t index;
		bool got = false;
		uint32_t rate = atomic_load(&r->rate);
		/* A jump in the signal that the interface never saw would read as a peak: from nothing
		 * to audio at the start, to another volume, or over frames that were left out. */
		uint32_t moment = rate / 20 + 2 * atomic_load(&r->quantum);
		if (!started) {
			oversample = tp_oversample(rate);
			settle = moment;
		}
		if (serial != atomic_load(&r->gain_serial)) {
			serial = atomic_load(&r->gain_serial);
			settle = moment > settle ? moment : settle;
			memset(levels, 0, sizeof(levels));
		}
		if (lost != atomic_load(&r->lost)) {
			lost = atomic_load(&r->lost);
			settle = r->ring_size / channels + moment;      /* all that waits, too */
		}
		while (rate && spa_ringbuffer_get_read_index(&r->ring, &index) >= (int32_t)floats) {
			spa_ringbuffer_read_data(&r->ring, r->ring_data, r->ring_size * sizeof(float),
						 (index & (r->ring_size - 1)) * sizeof(float),
						 in, floats * sizeof(float));
			spa_ringbuffer_read_update(&r->ring, (int32_t)(index + floats));
			for (uint32_t c = 0; c < channels; c++) {
				float block[TP_BLOCK];
				for (uint32_t f = 0; f < TP_BLOCK; f++)
					block[f] = in[f * channels + c];
				float peak = tp_block(&state[c], block, oversample);
				if (settle == 0)
					levels[c] = fmaxf(levels[c], peak * atomic_load(&r->gain[c]));
			}
			settle -= settle < TP_BLOCK ? settle : TP_BLOCK;
			got = true;
		}
		if (got && !started) {
			started = true;
			printf("started %u\n", atomic_load(&r->rate));
		}
		if (got) {
			printf("levels");
			for (uint32_t c = 0; c < channels; c++)
				printf(" %.4g", (double)levels[c]);
			printf("\n");
			fflush(stdout);
			memset(levels, 0, sizeof(levels));
		}
		struct timespec ts = { 0, 20 * 1000 * 1000 };
		nanosleep(&ts, NULL);
	}
	free(state);
	free(in);
	return NULL;
}

/* ---------- audio thread ---------- */

static void on_process(void *data, struct spa_io_position *position)
{
	struct rec *r = data;
	uint32_t frames = position->clock.duration;
	uint32_t rate = position->clock.rate.denom;
	uint32_t channels = (uint32_t)r->n_channels;

	const float *in[MAX_CHANNELS];

	/* Take every port's buffer in every cycle, used or not: a buffer left waiting stalls its
	 * port on PipeWire 1.0. */
	for (uint32_t c = 0; c < channels; c++)
		in[c] = pw_filter_get_dsp_buffer(r->ports[c], frames);
	if (!atomic_load_explicit(&r->capturing, memory_order_relaxed) || frames == 0)
		return;
	atomic_store_explicit(&r->quantum, frames, memory_order_relaxed);
	uint32_t was = atomic_load_explicit(&r->rate, memory_order_relaxed);
	if (was == 0) {
		atomic_store(&r->rate, rate);
	} else if (was != rate) {
		atomic_store(&r->capturing, false);
		request_stop(r, STOP_RATE);
		return;
	}

	uint32_t index;
	int32_t filled = spa_ringbuffer_get_write_index(&r->ring, &index);
	uint32_t floats = frames * channels;
	if (filled < 0 || (uint32_t)filled + floats > r->ring_size) {
		atomic_fetch_add_explicit(&r->lost, frames, memory_order_relaxed);
		return;
	}
	uint32_t mask = r->ring_size - 1;
	for (uint32_t c = 0; c < channels; c++) {
		uint32_t at = index + c;
		if (in[c] == NULL) {
			for (uint32_t f = 0; f < frames; f++, at += channels)
				r->ring_data[at & mask] = 0.0f;
		} else {
			for (uint32_t f = 0; f < frames; f++, at += channels)
				r->ring_data[at & mask] = in[c][f];
		}
	}
	spa_ringbuffer_write_update(&r->ring, (int32_t)(index + floats));
}

static void on_filter_state(void *data, enum pw_filter_state old, enum pw_filter_state state,
			    const char *error)
{
	struct rec *r = data;
	if (state == PW_FILTER_STATE_ERROR) {
		fprintf(stderr, "openface-mixer-recorder: PipeWire: %s\n", error ? error : "error");
		request_stop(r, STOP_PW);
	}
}

static const struct pw_filter_events filter_events = {
	PW_VERSION_FILTER_EVENTS,
	.state_changed = on_filter_state,
	.process = on_process,
};

/* ---------- finding and linking the interface's ports ---------- */

static struct obj *find_node(struct rec *r, const char *name)
{
	for (int i = 0; name && i < r->n_objs; i++)
		if (r->objs[i].type == 1 && strcmp(r->objs[i].name, name) == 0)
			return &r->objs[i];
	return NULL;
}

static struct obj *find_port(struct rec *r, uint32_t node_id, const char *name, bool dir_out)
{
	for (int i = 0; i < r->n_objs; i++) {
		struct obj *o = &r->objs[i];
		if (o->type == 2 && o->node_id == node_id && o->dir_out == dir_out &&
		    strcmp(o->name, name) == 0)
			return o;
	}
	return NULL;
}

/* The interface's output port for a PCM channel: capture_AUXn or, for a playback channel, the
 * playback device's monitor_AUXn. In a stereo profile channels 1 and 2 are FL and FR. */
static struct obj *source_port(struct rec *r, bool playback, int pcm)
{
	struct obj *node = find_node(r, playback ? r->playback_node : r->capture_node);
	const char *kind = playback ? "monitor" : "capture";
	char name[32];
	if (node == NULL)
		return NULL;
	snprintf(name, sizeof(name), "%s_AUX%d", kind, pcm);
	struct obj *port = find_port(r, node->id, name, true);
	if (port == NULL && pcm < 2) {
		snprintf(name, sizeof(name), "%s_%s", kind, pcm ? "FR" : "FL");
		port = find_port(r, node->id, name, true);
	}
	return port;
}

/* Looks every channel's two ports up (0 for one that isn't there). Returns how many channels are
 * still missing; with `report`, prints them as the "missing" line. */
static int resolve(struct rec *r, bool report)
{
	struct obj *self = find_node(r, r->node_name);
	int missing = 0;
	if (report)
		printf("missing");
	for (int i = 0; i < r->n_tracks; i++) {
		struct track *t = &r->tracks[i];
		for (int c = 0; c < t->channels; c++) {
			int ch = t->first + c;
			char name[16];
			snprintf(name, sizeof(name), "in_%d", ch);
			struct obj *from = source_port(r, t->playback, t->pcm[c]);
			struct obj *to = self ? find_port(r, self->id, name, false) : NULL;
			if (from == NULL || to == NULL) {
				missing++;
				r->out_port_id[ch] = r->in_port_id[ch] = 0;
				if (report && from == NULL)
					printf(" %s:%d", t->playback ? "play" : "in", t->pcm[c]);
				continue;
			}
			r->out_port_id[ch] = from->id;
			r->in_port_id[ch] = to->id;
		}
	}
	if (report) {
		printf("\n");
		fflush(stdout);
	}
	return missing;
}

/* ---------- the volume between PipeWire and the interface ---------- */

/* The inputs come after the capture node's volume, and the playback device's monitor ports
 * before the playback node's: neither is the level at the interface. Which of a node's volumes
 * it applies follows PipeWire's audioconvert: with the sound card's routes the "soft" ones (the
 * hardware does the rest), without (the Pro Audio profile) the channel volumes. */
static void on_volume_param(void *data, int seq, uint32_t id, uint32_t index, uint32_t next,
			    const struct spa_pod *param)
{
	struct volume *v = data;
	struct rec *r = v->rec;
	float master = 1.0f, volumes[MAX_CHANNELS];
	uint32_t n = 0;
	bool mute = false, changed = false;
	const struct spa_pod_prop *prop;

	if (id != SPA_PARAM_Props || param == NULL || !spa_pod_is_object(param))
		return;
	SPA_POD_OBJECT_FOREACH((const struct spa_pod_object *)param, prop) {
		if (prop->key == SPA_PROP_volume)
			spa_pod_get_float(&prop->value, &master);
		else if (prop->key == (v->routes ? SPA_PROP_softMute : SPA_PROP_mute))
			spa_pod_get_bool(&prop->value, &mute);
		else if (prop->key == (v->routes ? SPA_PROP_softVolumes : SPA_PROP_channelVolumes))
			n = spa_pod_copy_array(&prop->value, SPA_TYPE_Float, volumes, MAX_CHANNELS);
	}
	if (n == 0)
		return;                 /* the node's other Props object */
	for (int i = 0; i < r->n_tracks; i++) {
		const struct track *t = &r->tracks[i];
		if (t->playback != v->playback)
			continue;
		float gain = 1.0f;
		if ((uint32_t)t->pcm[0] < n || n == 1)
			gain = mute ? 0.0f : master * volumes[n == 1 ? 0 : t->pcm[0]];
		if (v->playback)
			gain = v->monitor ? 1.0f : gain;
		else
			gain = gain > 0.0f ? 1.0f / gain : 0.0f;
		if (gain != atomic_load(&r->gain[t->first])) {
			atomic_store(&r->gain[t->first], gain);
			changed = true;
		}
	}
	if (changed)
		atomic_fetch_add(&r->gain_serial, 1);
}

static void on_volume_info(void *data, const struct pw_node_info *info)
{
	struct volume *v = data;
	const char *s;
	if (!(info->change_mask & PW_NODE_CHANGE_MASK_PROPS) || info->props == NULL)
		return;
	if ((s = spa_dict_lookup(info->props, "device.routes")) != NULL)
		v->routes = atoi(s) > 0;
	if ((s = spa_dict_lookup(info->props, "monitor.channel-volumes")) != NULL)
		v->monitor = spa_atob(s);
}

static const struct pw_node_events volume_events = {
	PW_VERSION_NODE_EVENTS,
	.info = on_volume_info,         /* comes before the first param */
	.param = on_volume_param,
};

static void watch_volumes(struct rec *r)
{
	for (int i = 0; i < 2; i++) {
		struct volume *v = &r->volumes[i];
		struct obj *node = find_node(r, i ? r->playback_node : r->capture_node);
		uint32_t ids[] = { SPA_PARAM_Props };
		if (node == NULL)
			continue;
		v->rec = r;
		v->playback = i == 1;
		v->node = pw_registry_bind(r->registry, node->id, PW_TYPE_INTERFACE_Node,
					   PW_VERSION_NODE, 0);
		if (v->node == NULL)
			continue;
		pw_proxy_add_object_listener(v->node, &v->listener, &volume_events, v);
		pw_node_subscribe_params((struct pw_node *)v->node, ids, 1);
	}
}

static void make_links(struct rec *r)
{
	if (r->meter)
		watch_volumes(r);
	r->n_links = 0;
	for (int ch = 0; ch < r->n_channels; ch++) {
		if (r->out_port_id[ch] == 0)
			continue;               /* metering without it */
		r->n_links++;
		struct pw_properties *p = pw_properties_new(NULL, NULL);
		pw_properties_setf(p, PW_KEY_LINK_OUTPUT_PORT, "%u", r->out_port_id[ch]);
		pw_properties_setf(p, PW_KEY_LINK_INPUT_PORT, "%u", r->in_port_id[ch]);
		r->links[ch] = pw_core_create_object(r->core, "link-factory", PW_TYPE_INTERFACE_Link,
						     PW_VERSION_LINK, &p->dict, 0);
		pw_properties_free(p);
	}
	r->linking = true;
}

static int links_present(struct rec *r)
{
	int n = 0;
	for (int ch = 0; ch < r->n_channels; ch++)
		for (int i = 0; r->out_port_id[ch] && i < r->n_objs; i++)
			if (r->objs[i].type == 3 && r->objs[i].out_port == r->out_port_id[ch] &&
			    r->objs[i].in_port == r->in_port_id[ch]) {
				n++;
				break;
			}
	return n;
}

/* Ten times a second: link once everything is there, start once every link is, and stop when a
 * link goes (the interface was unplugged, or its profile or sample rate changed its ports). */
static void on_timer(void *data, uint64_t expirations)
{
	struct rec *r = data;
	r->ticks++;
	if (!r->linking) {
		if (resolve(r, false) == 0) {
			make_links(r);
			r->ticks = 0;
		} else if (r->ticks >= FIND_TICKS) {
			if (r->meter && resolve(r, true) < r->n_channels) {
				make_links(r);
				r->ticks = 0;
				return;
			}
			if (!r->meter)
				resolve(r, true);
			request_stop(r, STOP_DEVICE);
		}
		return;
	}
	int present = links_present(r);
	if (!atomic_load(&r->capturing) && atomic_load(&r->stop) == STOP_NONE) {
		if (present == r->n_links) {
			atomic_store(&r->capturing, true);
		} else if (r->ticks >= FIND_TICKS) {
			fprintf(stderr, "openface-mixer-recorder: PipeWire did not make the links\n");
			request_stop(r, STOP_DEVICE);
		}
	} else if (present != r->n_links) {
		atomic_store(&r->capturing, false);
		request_stop(r, STOP_DEVICE);
	}
}

static void registry_global(void *data, uint32_t id, uint32_t permissions, const char *type,
			    uint32_t version, const struct spa_dict *props)
{
	struct rec *r = data;
	struct obj o = { .id = id };
	const char *v;

	if (props == NULL || r->n_objs >= MAX_OBJ)
		return;
	if (strcmp(type, PW_TYPE_INTERFACE_Node) == 0) {
		o.type = 1;
		if ((v = spa_dict_lookup(props, PW_KEY_NODE_NAME)) == NULL)
			return;
		snprintf(o.name, sizeof(o.name), "%s", v);
	} else if (strcmp(type, PW_TYPE_INTERFACE_Port) == 0) {
		o.type = 2;
		if ((v = spa_dict_lookup(props, PW_KEY_PORT_NAME)) == NULL)
			return;
		snprintf(o.name, sizeof(o.name), "%s", v);
		if ((v = spa_dict_lookup(props, PW_KEY_NODE_ID)) == NULL)
			return;
		o.node_id = (uint32_t)atoi(v);
		v = spa_dict_lookup(props, PW_KEY_PORT_DIRECTION);
		o.dir_out = v && strcmp(v, "out") == 0;
	} else if (strcmp(type, PW_TYPE_INTERFACE_Link) == 0) {
		o.type = 3;
		if ((v = spa_dict_lookup(props, PW_KEY_LINK_OUTPUT_PORT)) == NULL)
			return;
		o.out_port = (uint32_t)atoi(v);
		if ((v = spa_dict_lookup(props, PW_KEY_LINK_INPUT_PORT)) == NULL)
			return;
		o.in_port = (uint32_t)atoi(v);
	} else {
		return;
	}
	r->objs[r->n_objs++] = o;
}

static void registry_global_remove(void *data, uint32_t id)
{
	struct rec *r = data;
	for (int i = 0; i < r->n_objs; i++)
		if (r->objs[i].id == id) {
			r->objs[i] = r->objs[--r->n_objs];
			return;
		}
}

static const struct pw_registry_events registry_events = {
	PW_VERSION_REGISTRY_EVENTS,
	.global = registry_global,
	.global_remove = registry_global_remove,
};

static void on_core_error(void *data, uint32_t id, int seq, int res, const char *message)
{
	struct rec *r = data;
	if (id == PW_ID_CORE && res == -EPIPE)
		request_stop(r, STOP_PW);
}

static const struct pw_core_events core_events = {
	PW_VERSION_CORE_EVENTS,
	.error = on_core_error,
};

/* ---------- command line ---------- */

/* "in:3:Kick.wav", "play:0,1:DAW.wav" */
static bool parse_track(struct rec *r, const char *arg)
{
	struct track *t = &r->tracks[r->n_tracks];
	char kind[8];
	int a = -1, b = -1, used = 0;

	if (r->n_tracks >= MAX_TRACKS)
		return false;
	if (sscanf(arg, "%7[a-z]:%d,%d:%n", kind, &a, &b, &used) == 3 && used > 0) {
		t->channels = 2;
	} else if (sscanf(arg, "%7[a-z]:%d:%n", kind, &a, &used) == 2 && used > 0) {
		t->channels = 1;
	} else {
		return false;
	}
	if (strcmp(kind, "in") != 0 && strcmp(kind, "play") != 0)
		return false;
	const char *file = arg + used;
	if (a < 0 || (t->channels == 2 && b < 0) || *file == '\0' || *file == '.' ||
	    strchr(file, '/') != NULL || strlen(file) >= sizeof(t->file) ||
	    r->n_channels + t->channels > MAX_CHANNELS)
		return false;
	for (int i = 0; i < r->n_tracks; i++)
		if (strcmp(r->tracks[i].file, file) == 0)
			return false;
	t->playback = strcmp(kind, "play") == 0;
	t->pcm[0] = a;
	t->pcm[1] = b;
	t->first = r->n_channels;
	t->fd = -1;
	size_t len = strlen(file);
	t->flac = len > 5 && strcasecmp(file + len - 5, ".flac") == 0;
	if (t->flac && !flac_load())
		return false;           /* no FLAC encoder here: see --formats */
	snprintf(t->file, sizeof(t->file), "%s", file);
	r->n_channels += t->channels;
	r->n_tracks++;
	return true;
}

/* "in:0-33": channels 0 to 33, a track each. */
static bool parse_meter(struct rec *r, const char *arg)
{
	char kind[8];
	int first = -1, last = -1, used = 0;
	if (sscanf(arg, "%7[a-z]:%d-%d%n", kind, &first, &last, &used) != 3 || arg[used] != '\0' ||
	    (strcmp(kind, "in") != 0 && strcmp(kind, "play") != 0) || first < 0 || last < first ||
	    last - first >= MAX_CHANNELS - r->n_channels)
		return false;
	for (int pcm = first; pcm <= last; pcm++) {
		struct track *t = &r->tracks[r->n_tracks++];
		t->playback = strcmp(kind, "play") == 0;
		t->channels = 1;
		t->pcm[0] = pcm;
		t->first = r->n_channels++;
		t->fd = -1;
	}
	r->meter = true;
	return true;
}

static int usage(void)
{
	fprintf(stderr, "usage: openface-mixer-recorder --capture-node NAME --playback-node NAME "
		"--dir DIR --track in|play:CH[,CH]:FILE.wav|FILE.flac ... [--stdin]\n"
		"       openface-mixer-recorder --capture-node NAME --playback-node NAME "
		"--meter in|play:FIRST-LAST ... [--stdin]\n"
		"       openface-mixer-recorder --formats\n");
	return 64;
}

int main(int argc, char *argv[])
{
	static struct rec r;
	bool watch_stdin = false;
	int status = 0;

	for (int i = 1; i < argc; i++) {
		const char *value = i + 1 < argc ? argv[i + 1] : NULL;
		if (strcmp(argv[i], "--formats") == 0) {
			puts(flac_load() ? "wav flac" : "wav");
			return 0;
		} else if (strcmp(argv[i], "--stdin") == 0) {
			watch_stdin = true;
		} else if (value == NULL) {
			return usage();
		} else if (strcmp(argv[i], "--capture-node") == 0) {
			r.capture_node = argv[++i];
		} else if (strcmp(argv[i], "--playback-node") == 0) {
			r.playback_node = argv[++i];
		} else if (strcmp(argv[i], "--dir") == 0) {
			r.dir = argv[++i];
		} else if (strcmp(argv[i], "--track") == 0) {
			if (!parse_track(&r, argv[++i])) {
				fprintf(stderr, "openface-mixer-recorder: bad track %s\n", argv[i]);
				return 64;
			}
		} else if (strcmp(argv[i], "--meter") == 0) {
			if (!parse_meter(&r, argv[++i])) {
				fprintf(stderr, "openface-mixer-recorder: bad meter %s\n", argv[i]);
				return 64;
			}
		} else {
			return usage();
		}
	}
	for (int i = 0; i < r.n_tracks; i++)
		if (r.meter == (r.tracks[i].file[0] != '\0'))
			return usage();         /* one or the other */
	if (r.n_tracks == 0 || (!r.meter && (r.dir == NULL || access(r.dir, W_OK | X_OK) != 0)))
		return usage();

	for (int ch = 0; ch < r.n_channels; ch++)
		atomic_init(&r.gain[ch], 1.0f);
	r.ring_size = 1;
	while (r.ring_size < (r.meter ? METER_FRAMES : RING_FRAMES) * (uint32_t)r.n_channels)
		r.ring_size <<= 1;
	r.ring_data = calloc(r.ring_size, sizeof(float));
	if (r.ring_data == NULL)
		return 1;
	spa_ringbuffer_init(&r.ring);

	pw_init(&argc, &argv);
	r.loop = pw_main_loop_new(NULL);
	struct pw_loop *loop = pw_main_loop_get_loop(r.loop);
	r.stop_event = pw_loop_add_event(loop, on_stop_event, &r);
	pw_loop_add_signal(loop, SIGINT, on_signal, &r);
	pw_loop_add_signal(loop, SIGTERM, on_signal, &r);
	if (watch_stdin)
		pw_loop_add_io(loop, STDIN_FILENO, SPA_IO_IN | SPA_IO_HUP | SPA_IO_ERR, false,
			       on_stdin, &r);

	r.context = pw_context_new(loop, NULL, 0);
	r.core = r.context ? pw_context_connect(r.context, NULL, 0) : NULL;
	if (r.core == NULL) {
		fprintf(stderr, "openface-mixer-recorder: PipeWire is not running\n");
		printf("stopped pipewire-gone 0 0\n");
		return 3;
	}
	pw_core_add_listener(r.core, &r.core_listener, &core_events, &r);
	r.registry = pw_core_get_registry(r.core, PW_VERSION_REGISTRY, 0);
	pw_registry_add_listener(r.registry, &r.registry_listener, &registry_events, &r);

	/* As the engine's routing filter: a DSP filter no session manager links or configures. */
	snprintf(r.node_name, sizeof(r.node_name), "openface-mixer-recorder-%d", (int)getpid());
	r.filter = pw_filter_new(r.core, r.node_name, pw_properties_new(
			PW_KEY_NODE_NAME, r.node_name,
			PW_KEY_NODE_DESCRIPTION, r.meter ? "Openface Mixer true-peak meter" : "Openface Mixer recorder",
			PW_KEY_MEDIA_TYPE, "Audio", PW_KEY_MEDIA_CATEGORY, "Filter",
			PW_KEY_MEDIA_ROLE, "DSP", PW_KEY_NODE_AUTOCONNECT, "false",
			"node.virtual", "true", "wireplumber.is-virtual", "true", NULL));
	if (r.filter == NULL)
		return 1;
	pw_filter_add_listener(r.filter, &r.filter_listener, &filter_events, &r);
	for (int ch = 0; ch < r.n_channels; ch++) {
		char name[16];
		snprintf(name, sizeof(name), "in_%d", ch);
		r.ports[ch] = pw_filter_add_port(r.filter, PW_DIRECTION_INPUT,
				PW_FILTER_PORT_FLAG_MAP_BUFFERS, 1,
				pw_properties_new(PW_KEY_FORMAT_DSP, "32 bit float mono audio",
						  PW_KEY_PORT_NAME, name, NULL), NULL, 0);
		if (r.ports[ch] == NULL)
			return 1;
	}
	if (pw_filter_connect(r.filter, PW_FILTER_FLAG_RT_PROCESS, NULL, 0) < 0)
		return 1;

	if (pthread_create(&r.writer, NULL, r.meter ? meter_main : writer_main, &r) != 0)
		return 1;
	r.writer_started = true;

	struct timespec every = { 0, 100 * 1000 * 1000 };
	r.timer = pw_loop_add_timer(loop, on_timer, &r);
	pw_loop_update_timer(loop, r.timer, &every, &every, false);

	pw_main_loop_run(r.loop);

	atomic_store(&r.capturing, false);
	pw_filter_destroy(r.filter);            /* no more process calls */
	atomic_store(&r.writer_quit, true);
	pthread_join(r.writer, NULL);

	int reason = atomic_load(&r.stop);
	if (!r.linking || atomic_load(&r.rate) == 0)
		status = reason == STOP_USER ? 0 : 2;   /* nothing was recorded */
	printf("stopped %s %llu %llu\n", stop_names[reason], (unsigned long long)r.frames,
	       (unsigned long long)atomic_load(&r.lost));
	fflush(stdout);

	pw_proxy_destroy((struct pw_proxy *)r.registry);
	pw_core_disconnect(r.core);
	pw_context_destroy(r.context);
	pw_main_loop_destroy(r.loop);
	pw_deinit();
	free(r.ring_data);
	return status;
}
