/*
 * Fireface USB Class Compliant backends: DSP mixer, settings and meters via SysEx.
 * See fireface_usb.h for the protocol.
 */
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#include <sound/asound.h>
#include <sound/asequencer.h>

#include "backend.h"
#include "digiface_usb.h"   /* DFU_STATE_* */
#include "fireface_fw.h"
#include "fireface_usb.h"

#define SEQ_DEVICE      "/dev/snd/seq"
#define UNSENT          0xffffffffu
#define DEFAULT_BUDGET  384        /* bytes per tick when the MIDI buffer can't be read */
#define BUDGET_MARGIN   128        /* left free for other writers (PipeWire's MIDI bridge) */
#define LEVELS_TIMEOUT_MS 1000     /* meters count as live while level packets keep coming */
#define CLOCK_READBACK_MS 1500   /* wait before asking for the clock source after setting it */
#define WRITE_TIMEOUT_MS 200
/* What the unit's DSP keeps up with, which is less than its MIDI port takes: a UCX II sent 330
 * messages every 20 ms acted on the first 200 or so and dropped the rest without a word, and
 * lost none at 160 (issue #90). */
#define MSGS_PER_MS     8
#define MSGS_PER_SYNC   160
#define SEQ_EXT_MASK    0xc0000000u  /* flag bits the kernel keeps in ext.len */
#ifndef SNDRV_SEQ_PORT_CAP_UMP_ENDPOINT
#define SNDRV_SEQ_PORT_CAP_UMP_ENDPOINT (1 << 9)   /* kernel headers before 6.5 */
#endif
#ifndef SNDRV_SEQ_PORT_CAP_INACTIVE
#define SNDRV_SEQ_PORT_CAP_INACTIVE (1 << 8)
#endif

static const uint8_t SYSEX_HEAD[] = { 0xf0, 0x00, 0x20, 0x0d, 0x10 };

const struct ffusb_model ff802usb_model = {
	.card = "Fireface 802 (", .n_in = FF802_N_IN, .n_out = FF802_N_OUT,
	.n_src_in = FF802_PLAY_SRC, .control_port = 1, .vol_reg = 0x1e00, .vol_step = 0x100,
	.clock_reg = 0x3d20, .rate_reg = 0x3d21, .dump = 0x3f990812,
};
const struct ffusb_model ucx2usb_model = {
	.card = "Fireface UCX II", .n_in = 20, .n_out = 20,
	.n_src_in = 20, .control_port = 1, .vol_reg = 0x0500, .vol_step = 0x40,
	.clock_reg = 0x3064, .rate_reg = 0x3065, .dump = 0x3e0467cd, .dump_end = 0x2fc0,
	.room_reg = 0x3400, .room_report = 0x35d0, .room_n = 20 * 0x20,
	.autoset_reg = 0x000a, .gain_reg = 0x0008,
};
const struct ffusb_model ufxusb_model = {
	.card = "Fireface UFX (", .n_in = 30, .n_out = 30,
	.n_src_in = 30, .control_port = 2, .vol_reg = 0x1e00, .vol_step = 0x100,
	.clock_reg = 0x3d20, .rate_reg = 0x3d21, .dump = 0x3f990812,
};
const struct ffusb_model ufx2usb_model = {
	.card = "Fireface UFX II", .n_in = 30, .n_out = 30,
	.n_src_in = 30, .control_port = 2, .vol_reg = 0x05a0, .vol_step = 0x30,
	.clock_reg = 0x3064, .rate_reg = 0x3065, .dump = 0x3e03234a,
	.mixer_in_base = 0x4000, .mixer_play_base = 0x4780, .mixer_stride = 0x40,
	.mixer_v2 = true,
};
const struct ffusb_model ufx3usb_model = {
	.card = "Fireface UFX III", .n_in = 94, .n_out = 94,
	.n_src_in = 94, .control_port = 3, .vol_reg = 0x11a0, .vol_step = 0x30,
	.clock_reg = 0x3064, .rate_reg = 0x3065, .dump = 0x3e0467cd,
	.mixer_in_base = 0x4000, .mixer_play_base = 0x5780, .mixer_stride = 0x40,
	.mixer_v2 = true,
};
const struct ffusb_model ufxplususb_model = {
	.card = "Fireface UFX+", .n_in = 94, .n_out = 94,
	.n_src_in = 94, .control_port = -1, .vol_reg = 0x11a0, .vol_step = 0x30,
	.clock_reg = 0x3064, .rate_reg = 0x3065, .dump = 0x3e0467cd,
	.mixer_in_base = 0x4000, .mixer_play_base = 0x5780, .mixer_stride = 0x40,
	.mixer_v2 = true, .mixer_ufxplus = true,
};

/* ---------- encoding (no I/O) ---------- */

uint16_t ff802usb_encode_gain(float lin)
{
	/* oscmix: L * 0x1000 | 0x8000 above -6 dB, L * 0x8000 below (finer steps) */
	if (!(lin > 0.0f || lin < 0.0f))
		return 0;
	/* both are signed 15 bit numbers: 0x4000 in the fine steps is -0.5, not 0.5, and a
	 * negative gain inverts the phase */
	double mag = fabs((double)lin);
	long v = lround(mag * 32768.0);
	uint16_t coarse = 0;
	if (v >= 0x4000) {
		coarse = 0x8000;
		v = lround(mag * 4096.0);
		if (v > 0x2000)
			v = 0x2000;
	} else if (v < 1) {
		v = 1;
	}
	return (uint16_t)(coarse | ((lin < 0.0f ? -v : v) & 0x7fff));
}

uint32_t ffusb_mix_cmd(const struct ffusb_model *m, int out, int source, float lin)
{
	if (!m->mixer_v2) {
		int mixer_source = source < m->n_src_in ? source :
			FF802_PLAY_SRC + source - m->n_src_in;
		return ff802_mixer_cmd(out, mixer_source, ff802usb_encode_gain(lin));
	}

	int16_t db = m->mixer_ufxplus && !(lin > 0.0f) ? -3000 : ff802_out_vol(lin);
	uint16_t value = (uint16_t)db & 0x3fff;
	value |= (m->mixer_ufxplus ? 0 : 0x4000) | ((out & 1) << 15);
	uint16_t base = source < m->n_src_in ? m->mixer_in_base : m->mixer_play_base;
	int index = source < m->n_src_in ? source : source - m->n_src_in;
	uint16_t reg = base + index * m->mixer_stride + out / 2;
	return (uint32_t)reg << 16 | value;
}

static void put_word(uint8_t *p, uint32_t w)
{
	for (int i = 0; i < 5; i++)
		p[i] = (uint8_t)((w >> (7 * i)) & 0x7f);
}

static uint32_t get_word(const uint8_t *p)
{
	uint32_t w = 0;
	for (int i = 0; i < 5; i++)
		w |= (uint32_t)(p[i] & 0x7f) << (7 * i);
	return w;
}

void ff802usb_reg_msg(uint32_t word, uint8_t msg[FF802USB_MSG_LEN])
{
	memcpy(msg, SYSEX_HEAD, sizeof(SYSEX_HEAD));
	msg[5] = 0;
	put_word(msg + 6, ff802_parity(word));
	msg[11] = 0xf7;
}

uint32_t ffusb_vol_cmd(const struct ffusb_model *m, int out, int16_t vol)
{
	return (uint32_t)(m->vol_reg + m->vol_step * out) << 16 | (uint16_t)vol;
}

int ffusb_link_state(const struct ff802usb_info *info, long silent_ms)
{
	if (info->level_packets && silent_ms >= FFUSB_REPLY_TIMEOUT_MS)
		return -ENODATA;
	return info->replies ? DFU_STATE_ACTIVE : DFU_STATE_NO_REPLY;
}

uint32_t ff802usb_rate(unsigned int value)
{
	static const uint32_t rates[] = {
		32000, 44100, 48000, 64000, 88200, 96000, 128000, 176400, 192000,
	};
	return value < sizeof(rates) / sizeof(rates[0]) ? rates[value] : 0;
}

static void levels(const struct ffusb_model *m, int subid, const uint8_t *p, size_t n_words,
		   struct ofm_shm *s)
{
	float *dst, *rms;
	int n;

	switch (subid) {
	case 4: dst = s->peak_src; rms = s->rms_src; n = m->n_in; break;     /* inputs, pre FX */
	case 2: dst = s->peak_src + OFM_N_IN; rms = s->rms_src + OFM_N_IN; n = m->n_out;
		break;                                                    /* playback */
	case 5: dst = s->peak_out; rms = s->rms_out; n = m->n_out; break;  /* outputs, post fader */
	default: return;
	}
	for (int i = 0; i < n && 3 * (size_t)i + 2 < n_words; i++) {
		uint32_t peak = get_word(p + 5 * (3 * i + 2));
		float v = (float)((peak >> 4) & 0xffffff) / 8388608.0f;
		raise_peak(&dst[i], v > 1.0f ? 1.0f : v);
		/* twice the mean square of the peak words, as the Digiface's (oscmix, "Protocol") */
		uint64_t ms = get_word(p + 5 * (3 * i)) | (uint64_t)get_word(p + 5 * (3 * i + 1)) << 32;
		float r = (float)sqrt((double)ms / 0x1p55);
		raise_peak(&rms[i], r > 1.0f ? 1.0f : r);
	}
}

int ff802usb_handle_sysex(const uint8_t *msg, size_t len, struct ff802usb_info *info,
			  struct ofm_shm *s)
{
	if (len < sizeof(SYSEX_HEAD) + 2 || memcmp(msg, SYSEX_HEAD, sizeof(SYSEX_HEAD)) != 0 ||
	    msg[len - 1] != 0xf7)
		return -1;
	int subid = msg[5];
	const uint8_t *p = msg + 6;
	size_t n_words = (len - 7) / 5;
	info->replies++;

	if (subid == 0) {
		info->reg_packets++;
		for (size_t i = 0; i < n_words; i++) {
			uint32_t w = get_word(p + 5 * i);
			unsigned int reg = (w >> 16) & 0x7fff, val = w & 0xffff;
			if (info->reg_val) {
				info->reg_val[reg] = (uint16_t)val;
				info->reg_seen[reg / 8] |= (uint8_t)(1u << (reg % 8));
			}
			if (info->m->dump_end && reg == info->m->dump_end)
				info->dump_ended = true;
			if (reg == info->m->clock_reg)
				info->clock = (int)val;
			else if (reg == info->m->rate_reg)
				info->rate = (int)val;
			if (info->reported)
				info->reported(info->h, reg, (uint16_t)val);
		}
	} else if (subid >= 1 && subid <= 5) {
		info->level_packets++;
		levels(info->m, subid, p, n_words, s);
	}
	return subid;
}

void ff802usb_rx_feed(struct ff802usb_rx *rx, const uint8_t *data, size_t len,
		      struct ff802usb_info *info, struct ofm_shm *s)
{
	for (size_t i = 0; i < len; i++) {
		uint8_t b = data[i];
		if (b == 0xf0) {
			rx->in_sysex = 1;
			rx->len = 0;
		} else if (!rx->in_sysex || (b & 0x80 && b != 0xf7 && b < 0xf8)) {
			rx->in_sysex = 0;    /* not ours, or another message cut it short */
			continue;
		} else if (b >= 0xf8) {
			continue;            /* real-time bytes may sit inside SysEx */
		}
		if (rx->len < sizeof(rx->buf))
			rx->buf[rx->len++] = b;
		else
			rx->in_sysex = 0;
		if (b == 0xf7 && rx->in_sysex) {
			ff802usb_handle_sysex(rx->buf, rx->len, info, s);
			rx->in_sysex = 0;
		}
	}
}

long ffusb_paced_room(long avail, long elapsed_us)
{
	const long most = MSGS_PER_SYNC * FF802USB_MSG_LEN;
	long paced = elapsed_us >= 1000L * MSGS_PER_SYNC / MSGS_PER_MS ? most :
		     elapsed_us <= 0 ? 0 : elapsed_us * MSGS_PER_MS * FF802USB_MSG_LEN / 1000;
	return avail < paced ? avail : paced;
}

long ff802usb_proc_avail(const char *text, int sub)
{
	char head[32];
	snprintf(head, sizeof(head), "\nOutput %d\n", sub);
	const char *p = strstr(text, head);
	if (p == NULL)
		return -1;
	p += strlen(head);
	const char *end = strstr(p, "\nInput ");
	const char *next = strstr(p, "\nOutput ");
	if (next && (!end || next < end))
		end = next;
	const char *a = strstr(p, "Avail");
	if (a == NULL || (end && a > end))
		return -1;     /* the substream isn't open */
	a = strchr(a, ':');
	return a ? strtol(a + 1, NULL, 10) : -1;
}

/* ---------- ALSA sequencer ---------- */

/* The controls that are followed when they change on the unit: every output's volume, then the
 * Autoset and then the gain of the first inputs. Outputs are pairs in the app, and share a slot of ofm_shm.unit[]. */
#define FOLLOW_OUT  (2 * OFM_UNIT_VOLUMES)
#define FOLLOW_CMD  (OFM_N_UNIT - OFM_UNIT_VOLUMES)   /* those that are settings in dev_cmd */
#define N_FOLLOW    (FOLLOW_OUT + FOLLOW_CMD)

#define N_BEFORE    16   /* a send per 20 ms tick for FFUSB_CROSS_MS */

struct followed {
	bool heard;                 /* a report that may be a change, not looked at yet */
	bool crossed;               /* it came within FFUSB_CROSS_MS of the last send */
	uint16_t val;
	/* what it had before each send of the current run of them (a fader being dragged), the
	 * last N_BEFORE; UNSENT where there is none */
	uint32_t before[N_BEFORE];
	unsigned int n_before;
	struct timespec sent;       /* when that was */
	bool arrived;               /* the unit is known to have what was sent */
	bool in_dump;               /* reported since the dump was asked for */
};

struct ff802usb {
	const struct ffusb_model *m;
	int fd;
	struct snd_seq_addr me, dev;
	int card;
	int sub;                    /* the control port's rawmidi substream */
	char dev_name[64];

	struct ff802usb_rx rx;
	struct ff802usb_info info;
	unsigned int seen_levels;
	struct timespec last_levels;
	struct timespec last_reply;  /* the unit's last SysEx, or when the port was opened */
	struct timespec clock_written;   /* when the clock source was last set, for a fresh dump */
	bool clock_dump_due;
	unsigned int serial;

	struct timespec last_room;  /* when output_room() last gave out room */
	long budget;                /* bytes this sync may still send */
	uint32_t sent_gain[OFM_N_OUT][OFM_N_SRC];   /* encoded, or UNSENT */
	uint32_t sent_vol[OFM_N_OUT];
	uint32_t sent_cmd[OFM_N_DEV_CMD];
	int routes;

	/* compare and resend: what was sent since the last check, and the unit's registers */
	bool touched_gain[OFM_N_OUT][OFM_N_SRC];
	bool touched_vol[OFM_N_OUT];
	bool touched_cmd[OFM_N_DEV_CMD];
	bool touched;               /* any of them */
	struct timespec last_sent;  /* the last setting sync_mix sent */
	bool dump_asked;            /* a dump for the check is on its way */
	struct timespec dump_time;  /* when it was asked for */
	unsigned int seen_regs;     /* info.reg_packets at the last look */
	bool dump_came;             /* some of it has arrived, the last part at last_regs */
	struct timespec last_regs;
	int verify_round;           /* checks since the last one that found nothing to resend */
	uint16_t reg_val[FFUSB_N_REGS];
	uint8_t reg_seen[FFUSB_N_REGS / 8];

	/* changes made on the unit */
	struct followed followed[N_FOLLOW];
	int cmd_slot[FOLLOW_CMD];             /* the slot of dev_cmd that sets it, or -1 */
	bool linked[OFM_UNIT_INPUTS / 2];   /* the input pair is stereo in the unit */
	bool dumping;               /* a dump is coming, asked for at dump_asked_at */
	bool dump_overlaps;         /* the last one may not have been over then */
	struct timespec dump_asked_at;
};

bool ffusb_auto_verify = true;

static int seq_write_sysex(struct ff802usb *f, const uint8_t *msg, size_t len)
{
	uint8_t buf[sizeof(struct snd_seq_event) + 64];
	struct snd_seq_event ev = {
		.type = SNDRV_SEQ_EVENT_SYSEX,
		.flags = SNDRV_SEQ_EVENT_LENGTH_VARIABLE,
		.queue = SNDRV_SEQ_QUEUE_DIRECT,
		.source = f->me,
		.dest = { .client = SNDRV_SEQ_ADDRESS_SUBSCRIBERS, .port = 0 },
	};
	if (len > sizeof(buf) - sizeof(ev))
		return -EINVAL;
	ev.data.ext.len = (unsigned int)len;
	memcpy(buf, &ev, sizeof(ev));
	memcpy(buf + sizeof(ev), msg, len);
	for (;;) {
		ssize_t n = write(f->fd, buf, sizeof(ev) + len);
		if (n >= 0)
			return 0;
		if (errno == EINTR)
			continue;
		if (errno != EAGAIN)
			return -errno;
		struct pollfd p = { .fd = f->fd, .events = POLLOUT };
		if (poll(&p, 1, WRITE_TIMEOUT_MS) <= 0)
			return -ETIMEDOUT;
	}
}

static int write_reg(struct ff802usb *f, uint32_t word)
{
	uint8_t msg[FF802USB_MSG_LEN];
	ff802usb_reg_msg(word, msg);
	int r = ffusb_port.write(f, msg, sizeof(msg));
	if (r == 0)
		f->budget -= FF802USB_MSG_LEN;
	return r;
}

/* Reads every event waiting on the sequencer and handles the SysEx in it. */
static void seq_drain(struct ff802usb *f, struct ofm_shm *s)
{
	static uint8_t buf[16384];
	for (;;) {
		ssize_t n = read(f->fd, buf, sizeof(buf));
		if (n <= 0)
			return;
		size_t off = 0;
		while (off + sizeof(struct snd_seq_event) <= (size_t)n) {
			struct snd_seq_event ev;
			memcpy(&ev, buf + off, sizeof(ev));
			off += sizeof(ev);
			if ((ev.flags & SNDRV_SEQ_EVENT_LENGTH_MASK) != SNDRV_SEQ_EVENT_LENGTH_VARIABLE)
				continue;
			size_t len = ev.data.ext.len & ~SEQ_EXT_MASK;
			if (off + len > (size_t)n)
				return;
			if (ev.type == SNDRV_SEQ_EVENT_SYSEX && ev.source.client == f->dev.client)
				ff802usb_rx_feed(&f->rx, buf + off, len, &f->info, s);
			/* variable data is padded to whole event cells */
			off += (len + sizeof(ev) - 1) / sizeof(ev) * sizeof(ev);
		}
	}
}

int ffusb_select_control_port(int control_port, const unsigned int *caps, int n)
{
	unsigned int need = SNDRV_SEQ_PORT_CAP_READ | SNDRV_SEQ_PORT_CAP_WRITE |
			    SNDRV_SEQ_PORT_CAP_SUBS_READ | SNDRV_SEQ_PORT_CAP_SUBS_WRITE;
	int eligible = 0, last = -1, active = 0;
	for (int i = 0; i < n; i++) {
		if (caps[i] & (SNDRV_SEQ_PORT_CAP_UMP_ENDPOINT | SNDRV_SEQ_PORT_CAP_INACTIVE))
			continue;
		active++;
		last = i;
		if ((caps[i] & need) == need && control_port == eligible++)
			return i;
	}
	if (control_port < 0 && active >= 3 && last >= 0 && (caps[last] & need) == need)
		return last;
	return -1;
}

/* Finds the interface's sequencer client and the address of its control port. */
static int find_device(struct ff802usb *f)
{
	struct snd_seq_client_info ci;
	memset(&ci, 0, sizeof(ci));
	ci.client = -1;
	while (ioctl(f->fd, SNDRV_SEQ_IOCTL_QUERY_NEXT_CLIENT, &ci) == 0) {
		if (!ofm_card_match(ci.name, f->m->card))
			continue;
		/* its MIDI ports in order; a MIDI 2.0 (UMP) client adds an endpoint port first */
		struct snd_seq_port_info pi;
		memset(&pi, 0, sizeof(pi));
		pi.addr.client = (unsigned char)ci.client;
		pi.addr.port = 255;    /* QUERY_NEXT_PORT starts after this */
		struct snd_seq_addr addresses[256];
		unsigned int caps[256];
		int n = 0;
		while (n < 256 && ioctl(f->fd, SNDRV_SEQ_IOCTL_QUERY_NEXT_PORT, &pi) == 0) {
			addresses[n] = pi.addr;
			caps[n++] = pi.capability;
		}
		int selected = ffusb_select_control_port(f->m->control_port, caps, n);
		if (selected < 0)
			continue;
		f->dev = addresses[selected];
		f->card = ci.card;
		f->sub = f->m->control_port >= 0 ? f->m->control_port : 0;
		if (f->m->control_port < 0) {
			unsigned int need = SNDRV_SEQ_PORT_CAP_READ | SNDRV_SEQ_PORT_CAP_WRITE |
					    SNDRV_SEQ_PORT_CAP_SUBS_READ | SNDRV_SEQ_PORT_CAP_SUBS_WRITE;
			for (int i = 0; i < selected; i++) {
				if (caps[i] & (SNDRV_SEQ_PORT_CAP_UMP_ENDPOINT | SNDRV_SEQ_PORT_CAP_INACTIVE))
					continue;
				if ((caps[i] & need) != need) {
					f->sub = -1; /* the rawmidi substream number is ambiguous */
					break;
				}
				f->sub++;
			}
		}
		snprintf(f->dev_name, sizeof(f->dev_name), "%s", ci.name);
		return 0;
	}
	return -ENODEV;
}

static int subscribe(struct ff802usb *f, struct snd_seq_addr from, struct snd_seq_addr to)
{
	struct snd_seq_port_subscribe sub;
	memset(&sub, 0, sizeof(sub));
	sub.sender = from;
	sub.dest = to;
	return ioctl(f->fd, SNDRV_SEQ_IOCTL_SUBSCRIBE_PORT, &sub) == 0 ? 0 : -errno;
}

/* How many bytes the control port's MIDI output buffer can take now. */
static long buffer_room(struct ff802usb *f)
{
	char path[64], text[4096];
	if (f->card < 0)
		return DEFAULT_BUDGET;
	snprintf(path, sizeof(path), "/proc/asound/card%d/midi0", f->card);
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return DEFAULT_BUDGET;
	ssize_t n = read(fd, text, sizeof(text) - 1);
	close(fd);
	if (n <= 0)
		return DEFAULT_BUDGET;
	text[n] = '\0';
	long avail = ff802usb_proc_avail(text, f->sub);
	return avail < 0 ? DEFAULT_BUDGET : avail - BUDGET_MARGIN;
}

/* How many bytes to send now: what the buffer takes, and no faster than the unit works. A tick
 * that comes late is followed by one that comes early, so this goes by the time between them. */
static long output_room(struct ff802usb *f)
{
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	long s = (long)(now.tv_sec - f->last_room.tv_sec);
	long us = s > 1 ? 2000000 : s * 1000000 + (now.tv_nsec - f->last_room.tv_nsec) / 1000;
	f->last_room = now;
	return ffusb_paced_room(buffer_room(f), us);
}

struct ffusb_port ffusb_port = { seq_write_sysex, output_room };

/* ---------- backend ---------- */

static void forget_before(struct followed *w)
{
	memset(w->before, 0xff, sizeof(w->before));
	w->n_before = 0;
}

static bool had_before(const struct followed *w, uint16_t val)
{
	for (int i = 0; i < N_BEFORE; i++)
		if (w->before[i] == val)
			return true;
	return false;
}

static void forget_sent(struct ff802usb *f)
{
	memset(f->followed, 0, sizeof(f->followed));
	for (int i = 0; i < N_FOLLOW; i++)
		forget_before(&f->followed[i]);
	for (int i = 0; i < FOLLOW_CMD; i++)
		f->cmd_slot[i] = -1;
	memset(f->sent_gain, 0xff, sizeof(f->sent_gain));
	memset(f->sent_vol, 0xff, sizeof(f->sent_vol));
	memset(f->sent_cmd, 0, sizeof(f->sent_cmd));
	f->routes = 0;
	memset(f->touched_gain, 0, sizeof(f->touched_gain));
	memset(f->touched_vol, 0, sizeof(f->touched_vol));
	memset(f->touched_cmd, 0, sizeof(f->touched_cmd));
	f->touched = false;
	f->dump_asked = false;
	f->verify_round = 0;
}

static long ms_since(const struct timespec *t)
{
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	return (now.tv_sec - t->tv_sec) * 1000 + (now.tv_nsec - t->tv_nsec) / 1000000;
}

static int ask_for_dump(struct ff802usb *f)
{
	f->budget = FF802USB_MSG_LEN;
	int r = write_reg(f, f->m->dump);
	if (r < 0)
		return r;
	f->dump_overlaps = f->dumping;
	f->dumping = true;
	clock_gettime(CLOCK_MONOTONIC, &f->dump_asked_at);
	for (int i = 0; i < N_FOLLOW; i++)
		f->followed[i].in_dump = false;
	return 0;
}

/* ---------- changes made on the unit (see fireface_usb.h) ---------- */

/* The followed control behind a register, or -1. */
static int followed_reg(const struct ffusb_model *m, unsigned int reg)
{
	if (!m->autoset_reg)
		return -1;
	if (reg >= m->vol_reg && reg < (unsigned int)m->vol_reg + m->vol_step * FOLLOW_OUT)
		return (reg - m->vol_reg) % m->vol_step ? -1 : (int)(reg - m->vol_reg) / m->vol_step;
	int c = reg / 0x40;
	if (c >= OFM_UNIT_INPUTS)
		return -1;
	return reg % 0x40 == m->autoset_reg ? FOLLOW_OUT + c :
	       reg % 0x40 == m->gain_reg ? FOLLOW_OUT + OFM_UNIT_INPUTS + c : -1;
}

static unsigned int register_of(const struct ffusb_model *m, int i)
{
	if (i < FOLLOW_OUT)
		return (unsigned int)(m->vol_reg + m->vol_step * i);
	i -= FOLLOW_OUT;
	return (unsigned int)(0x40 * (i % OFM_UNIT_INPUTS) +
			      (i < OFM_UNIT_INPUTS ? m->autoset_reg : m->gain_reg));
}

static int unit_slot(int i)
{
	return i < FOLLOW_OUT ? i / 2 : i - FOLLOW_OUT + OFM_UNIT_VOLUMES;
}

/* The value a followed control was changed to on the unit, if the mix doesn't have it yet. */
static bool unit_change(const struct ofm_shm *s, int i, uint16_t *val)
{
	int slot = unit_slot(i);
	uint32_t ack = atomic_load_explicit(&s->unit_ack[slot], memory_order_acquire);
	uint32_t word = atomic_load_explicit(&s->unit[slot], memory_order_relaxed);
	if (word == ack)
		return false;
	*val = (uint16_t)word;
	return true;
}

/* An output's volume register: the unit's own change or else the mix's. *changed: the former. */
static uint16_t wanted_vol(const struct ff802usb *f, const struct ofm_shm *s, int o, bool *changed)
{
	uint16_t v;
	*changed = f->m->autoset_reg && o < FOLLOW_OUT && unit_change(s, o, &v);
	return *changed ? v : (uint16_t)ff802_out_vol(s->out_gain[o]);
}

/* The same for the setting in a slot of dev_cmd, whatever register it is for. */
static uint32_t wanted_cmd(struct ff802usb *f, const struct ofm_shm *s, int slot)
{
	uint32_t c = s->dev_cmd[slot];
	int i = c ? followed_reg(f->m, (c >> 16) & 0x7fff) : -1;
	uint16_t v;
	if (i < FOLLOW_OUT)
		return c;
	f->cmd_slot[i - FOLLOW_OUT] = slot;
	return ff802_parity(unit_change(s, i, &v) ? (c & 0x7fff0000) | v : c);
}

/* What was sent last to a followed control, or UNSENT. */
static uint32_t sent_to(const struct ff802usb *f, int i)
{
	if (i < FOLLOW_OUT)
		return f->sent_vol[i];
	int slot = f->cmd_slot[i - FOLLOW_OUT];
	return slot < 0 || !f->sent_cmd[slot] ? UNSENT : f->sent_cmd[slot] & 0xffff;
}

static bool *touched_flag(struct ff802usb *f, int i)
{
	return i < FOLLOW_OUT ? &f->touched_vol[i] : &f->touched_cmd[f->cmd_slot[i - FOLLOW_OUT]];
}

/* A followed control is about to be sent something else than before. */
static void note_send(struct ff802usb *f, int i, uint32_t before)
{
	struct followed *w = &f->followed[i];
	w->heard = w->arrived = false;
	if (ms_since(&w->sent) >= FFUSB_CROSS_MS)
		forget_before(w);
	w->before[w->n_before++ % N_BEFORE] = before;
	clock_gettime(CLOCK_MONOTONIC, &w->sent);
}

/* The unit reported a register (ff802usb_info.reported). */
static void unit_reported(void *h, unsigned int reg, uint16_t val)
{
	struct ff802usb *f = h;
	long asked = f->dumping ? ms_since(&f->dump_asked_at) : 0;
	if (asked >= FFUSB_DUMP_TIMEOUT_MS)
		f->dumping = false;
	/* what may still belong to the dump before this one */
	bool old = f->dumping && f->dump_overlaps && asked < FFUSB_DUMP_MIN_MS;
	if (f->m->dump_end && reg == f->m->dump_end && !old)
		f->dumping = false;
	int i = followed_reg(f->m, reg);
	if (i < 0 || old)
		return;
	struct followed *w = &f->followed[i];
	if (f->dumping && !w->in_dump) {
		w->in_dump = true;
		return;
	}
	w->heard = true;
	w->val = val;
	w->crossed = ms_since(&w->sent) < FFUSB_CROSS_MS;
}

static void now_has(struct ff802usb *f, int i, uint16_t val)
{
	forget_before(&f->followed[i]);
	if (i < FOLLOW_OUT)
		f->sent_vol[i] = val;
	else
		f->sent_cmd[f->cmd_slot[i - FOLLOW_OUT]] =
			ff802_parity((uint32_t)register_of(f->m, i) << 16 | val);
}

static void publish(struct ofm_shm *s, int slot, uint16_t val)
{
	uint32_t serial = atomic_load_explicit(&s->unit[slot], memory_order_relaxed) >> 16;
	atomic_store_explicit(&s->unit[slot], (serial % 0xffff + 1) << 16 | val,
			      memory_order_release);
}

/* Takes over what was changed on the unit, and passes it on to the GUI. */
static void take_unit_changes(struct ff802usb *f, struct ofm_shm *s)
{
	for (int i = 0; f->m->autoset_reg && i < N_FOLLOW; i++) {
		struct followed *w = &f->followed[i];
		if (!w->heard)
			continue;
		uint32_t sent = sent_to(f, i);
		bool changed;
		uint32_t want = i < FOLLOW_OUT ? wanted_vol(f, s, i, &changed) :
				sent == UNSENT ? 0 :
				wanted_cmd(f, s, f->cmd_slot[i - FOLLOW_OUT]) & 0xffff;
		if (sent != UNSENT && want == sent && ms_since(&w->sent) < FFUSB_CROSS_MS)
			continue;            /* a later report may take it back */
		w->heard = false;
		int slot = unit_slot(i);
		if (sent == UNSENT || want != sent || w->val == sent ||
		    (w->crossed && had_before(w, w->val)) || !ofm_unit_valid(slot, w->val))
			continue;

		now_has(f, i, w->val);
		w->arrived = true;
		/* a change that crossed one of the app's: which of the two the unit has now, the
		 * check will tell. Otherwise there is nothing to check. */
		if (!w->crossed)
			*touched_flag(f, i) = false;
		publish(s, slot, w->val);

		/* the other side of a pair has the same value in the app. The unit changes both
		 * when they are stereo there; the check finds it if it did not */
		int other = i ^ 1;
		if (i >= FOLLOW_OUT && !f->linked[(i - FOLLOW_OUT) % OFM_UNIT_INPUTS / 2])
			continue;
		if (i >= FOLLOW_OUT)
			publish(s, unit_slot(other), w->val);
		if (sent_to(f, other) == UNSENT || sent_to(f, other) == w->val)
			continue;
		now_has(f, other, w->val);
		*touched_flag(f, other) = true;
		f->touched = true;
		f->dump_asked = false;       /* a dump on its way may have the old value */
		clock_gettime(CLOCK_MONOTONIC, &f->last_sent);
	}
}

/* With a whole dump in: a control that had arrived, was not sent since and is reported with
 * another value was changed on the unit, and the report of that was lost. */
static void find_unit_changes(struct ff802usb *f)
{
	for (int i = 0; f->m->autoset_reg && i < N_FOLLOW; i++) {
		struct followed *w = &f->followed[i];
		unsigned int reg = register_of(f->m, i);
		if (!w->arrived || sent_to(f, i) == UNSENT || *touched_flag(f, i) ||
		    !(f->reg_seen[reg / 8] & (1u << (reg % 8))) || f->reg_val[reg] == sent_to(f, i))
			continue;
		w->heard = true;
		w->val = f->reg_val[reg];
		w->crossed = false;
	}
}

static void *create_model(const struct ffusb_model *m)
{
	struct ff802usb *f = calloc(1, sizeof(*f));
	if (f == NULL)
		return NULL;
	f->m = m;
	f->fd = -1;
	f->info = (struct ff802usb_info){ .m = m, .clock = -1, .rate = -1,
					  .reg_val = f->reg_val, .reg_seen = f->reg_seen,
					  .reported = unit_reported, .h = f };
	forget_sent(f);
	return f;
}

static void *create(void)
{
	return create_model(&ff802usb_model);
}

static void *create_ucx2(void)
{
	return create_model(&ucx2usb_model);
}

static void *create_ufx3(void)
{
	return create_model(&ufx3usb_model);
}

static void *create_ufxplus(void)
{
	return create_model(&ufxplususb_model);
}

static void *create_ufx(void)
{
	return create_model(&ufxusb_model);
}

static void *create_ufx2(void)
{
	return create_model(&ufx2usb_model);
}

static void close_dev(void *h)
{
	struct ff802usb *f = h;
	if (f->fd >= 0)
		close(f->fd);   /* closing the client drops its port and subscriptions */
	f->fd = -1;
	forget_sent(f);
}

static void destroy(void *h)
{
	close_dev(h);
	free(h);
}

static bool is_open(void *h)
{
	return ((struct ff802usb *)h)->fd >= 0;
}

static int open_dev(void *h)
{
	struct ff802usb *f = h;
	if (f->fd >= 0)
		return DFU_STATE_ACTIVE;

	f->fd = open(SEQ_DEVICE, O_RDWR | O_NONBLOCK | O_CLOEXEC);
	if (f->fd < 0)
		return errno == EACCES || errno == EPERM ? DFU_STATE_NO_ACCESS :
		       errno == ENOENT ? DFU_STATE_NO_DEVICE : DFU_STATE_ERROR;

	int state = DFU_STATE_ERROR, me = -1, r;
	if (find_device(f) < 0) {
		state = DFU_STATE_NO_DEVICE;
		goto fail;
	}
	if (ioctl(f->fd, SNDRV_SEQ_IOCTL_CLIENT_ID, &me) < 0)
		goto fail;

	struct snd_seq_client_info ci;
	memset(&ci, 0, sizeof(ci));
	ci.client = me;
	if (ioctl(f->fd, SNDRV_SEQ_IOCTL_GET_CLIENT_INFO, &ci) == 0) {
		snprintf(ci.name, sizeof(ci.name), "Openface Mixer");
		ioctl(f->fd, SNDRV_SEQ_IOCTL_SET_CLIENT_INFO, &ci);
	}

	/* room for a full register dump between two meter reads */
	struct snd_seq_client_pool pool;
	memset(&pool, 0, sizeof(pool));
	pool.client = me;
	if (ioctl(f->fd, SNDRV_SEQ_IOCTL_GET_CLIENT_POOL, &pool) == 0 && pool.input_pool < 2000) {
		pool.input_pool = 2000;
		ioctl(f->fd, SNDRV_SEQ_IOCTL_SET_CLIENT_POOL, &pool);
	}

	struct snd_seq_port_info pi;
	memset(&pi, 0, sizeof(pi));
	pi.addr.client = (unsigned char)me;
	snprintf(pi.name, sizeof(pi.name), "Openface control");
	pi.capability = SNDRV_SEQ_PORT_CAP_READ | SNDRV_SEQ_PORT_CAP_WRITE |
			SNDRV_SEQ_PORT_CAP_NO_EXPORT;
	pi.type = SNDRV_SEQ_PORT_TYPE_MIDI_GENERIC | SNDRV_SEQ_PORT_TYPE_APPLICATION;
	if (ioctl(f->fd, SNDRV_SEQ_IOCTL_CREATE_PORT, &pi) < 0)
		goto fail;
	f->me = pi.addr;

	/* the device's replies to us, and our commands to the device */
	if ((r = subscribe(f, f->dev, f->me)) < 0 || (r = subscribe(f, f->me, f->dev)) < 0) {
		state = r == -EBUSY ? DFU_STATE_BUSY : r == -EPERM ? DFU_STATE_NO_ACCESS
								  : DFU_STATE_ERROR;
		goto fail;
	}

	memset(&f->rx, 0, sizeof(f->rx));
	f->info = (struct ff802usb_info){ .m = f->m, .clock = -1, .rate = -1,
					  .reg_val = f->reg_val, .reg_seen = f->reg_seen,
					  .reported = unit_reported, .h = f };
	f->seen_levels = 0;
	clock_gettime(CLOCK_MONOTONIC, &f->last_levels);
	f->last_reply = f->last_levels;
	forget_sent(f);
	/* ask for every register, for the clock source and sample rate */
	f->dumping = true;           /* maybe, from an engine that ran before */
	ask_for_dump(f);
	return DFU_STATE_NO_REPLY;   /* open; ACTIVE once the unit has answered (link_state) */

fail:
	close(f->fd);
	f->fd = -1;
	return state;
}

/* Is the interface's sequencer client still there (it goes away when unplugged), and our
 * subscription to its control port with it? A port that was removed and came back between two
 * polls has the old address but no subscribers, so nothing we send would arrive. */
static bool device_present(struct ff802usb *f)
{
	struct snd_seq_client_info ci;
	struct snd_seq_port_subscribe sub;
	memset(&ci, 0, sizeof(ci));
	ci.client = f->dev.client;
	memset(&sub, 0, sizeof(sub));
	sub.sender = f->me;
	sub.dest = f->dev;
	return ioctl(f->fd, SNDRV_SEQ_IOCTL_GET_CLIENT_INFO, &ci) == 0 &&
	       strcmp(ci.name, f->dev_name) == 0 &&
	       ioctl(f->fd, SNDRV_SEQ_IOCTL_GET_SUBSCRIPTION, &sub) == 0;
}

static int link_state(struct ff802usb *f)
{
	return ffusb_link_state(&f->info, ms_since(&f->last_reply));
}

static bool answered(void *h)
{
	return link_state(h) == DFU_STATE_ACTIVE;
}

static int status(void *h, struct ofm_shm *s, bool *reset)
{
	struct ff802usb *f = h;
	if (!device_present(f))
		return -ENODEV;
	if (link_state(f) < 0)
		return -ENODATA;
	s->rate = f->info.rate >= 0 ? ff802usb_rate((unsigned int)f->info.rate) : 0;
	s->dev_status = f->info.rate >= 0 && f->info.clock >= 0
		? FF802USB_STATUS_VALID | (uint32_t)(f->info.rate & 0xff) << 8 |
		  (uint32_t)(f->info.clock & 0xff)
		: 0;
	*reset = false;
	return 0;
}

/* A setting sent with others right behind it. The unit now and then drops the first message of
 * such a group (about 1 in 5000, issue #90, measured on a UCX II), so a group starts with the
 * last keep-alive once more, which costs nothing if it is the one lost. With room for only one
 * message, that one goes alone. */
static int send_setting(struct ff802usb *f, uint32_t word, bool *primed)
{
	if (!*primed && f->budget >= 2 * FF802USB_MSG_LEN) {
		int r = write_reg(f, (uint32_t)FF802USB_REG_SERIAL << 16 | ((f->serial - 1) & 0xf));
		if (r < 0)
			return r;
	}
	*primed = true;
	int r = write_reg(f, word);
	if (r == 0) {
		clock_gettime(CLOCK_MONOTONIC, &f->last_sent);
		f->touched = true;
		f->dump_asked = false;   /* a dump asked for before this would compare old values */
	}
	return r;
}

static int sync_mix(void *h, struct ofm_shm *s, bool full)
{
	struct ff802usb *f = h;
	const struct ffusb_model *m = f->m;
	int r, routes = 0;

	if (full)
		forget_sent(f);
	long budget = f->budget = ffusb_port.room(f);
	bool room = true, primed = false;

	/* the mix first, it's what is heard; then the channel settings */
	int n_src = m->n_src_in + m->n_out;
	for (int o = 0; o < m->n_out; o++) {
		bool changed;
		uint32_t v = wanted_vol(f, s, o, &changed);
		/* volume only goes down to -65 dB. An output the app has muted or off stays silent
		 * until the app has taken in what was changed on the unit */
		bool muted = !(s->out_gain[o] > 0.0f) || (changed && v == (uint16_t)ff802_out_vol(0.0f));
		for (int k = 0; k < n_src; k++) {
			int shm_source = k < m->n_src_in ? k : OFM_N_IN + k - m->n_src_in;
			float lin = muted ? 0.0f : s->gain[o][shm_source];
			uint32_t g = ffusb_mix_cmd(m, o, k, lin);
			if (lin != 0.0f)
				routes++;
			if (g == f->sent_gain[o][k] || !(room = room && f->budget >= FF802USB_MSG_LEN))
				continue;
			if ((r = send_setting(f, g, &primed)) < 0)
				return r;
			f->sent_gain[o][k] = g;
			f->touched_gain[o][k] = true;
		}
		if (v != f->sent_vol[o] && (room = room && f->budget >= FF802USB_MSG_LEN)) {
			if ((r = send_setting(f, ffusb_vol_cmd(m, o, (int16_t)v), &primed)) < 0)
				return r;
			if (m->autoset_reg)
				note_send(f, o, f->sent_vol[o]);
			f->sent_vol[o] = v;
			f->touched_vol[o] = true;
		}
	}
	for (int i = 0; i < OFM_N_DEV_CMD; i++) {
		uint32_t c = wanted_cmd(f, s, i);
		unsigned int reg = (c >> 16) & 0x7fff;
		if (m->autoset_reg && (reg & 0x3f) == 2 && reg >> 6 < OFM_UNIT_INPUTS)
			f->linked[reg >> 7] = c & 1;    /* the stereo flag, input 1's 0x0002 */
		if (c == 0 || c == f->sent_cmd[i] || !(room = room && f->budget >= FF802USB_MSG_LEN))
			continue;
		if ((r = send_setting(f, c, &primed)) < 0)
			return r;
		int w = followed_reg(m, reg);
		if (w >= FOLLOW_OUT)
			note_send(f, w, f->sent_cmd[i] ? f->sent_cmd[i] & 0xffff : UNSENT);
		f->sent_cmd[i] = c;
		f->touched_cmd[i] = true;
		if (reg == m->clock_reg) {
			clock_gettime(CLOCK_MONOTONIC, &f->clock_written);
			f->clock_dump_due = true;
		}
	}
	f->routes = routes;
	/* more to send and the port is taking it: the unit's replies wait behind that, so this
	 * is not silence yet */
	if (!room && f->budget < budget)
		clock_gettime(CLOCK_MONOTONIC, &f->last_reply);
	return 0;   /* what didn't fit goes out on the next ticks */
}

/* ---------- compare and resend (see fireface_usb.h) ---------- */

int ffusb_verify_start(void *h)
{
	struct ff802usb *f = h;
	memset(f->reg_seen, 0, sizeof(f->reg_seen));
	f->info.dump_ended = false;
	f->dump_came = false;
	f->seen_regs = f->info.reg_packets;
	int r = ask_for_dump(f);
	if (r < 0)
		return r;
	f->dump_asked = true;
	clock_gettime(CLOCK_MONOTONIC, &f->dump_time);
	return 0;
}

/* Has the dump for the check come to its end? Called on every meter read. */
static bool dump_done(struct ff802usb *f)
{
	long asked = ms_since(&f->dump_time);
	if (f->info.reg_packets != f->seen_regs) {
		f->seen_regs = f->info.reg_packets;
		f->dump_came = true;
		clock_gettime(CLOCK_MONOTONIC, &f->last_regs);
	}
	if (asked < FFUSB_DUMP_MIN_MS)
		f->info.dump_ended = false;     /* the end of a dump asked for before this one */
	if (asked >= FFUSB_DUMP_TIMEOUT_MS)
		return true;
	if (f->m->dump_end)
		return f->info.dump_ended;
	return f->dump_came && ms_since(&f->last_regs) >= FFUSB_DUMP_QUIET_MS;
}

/* What the unit reported for a register word, against the word that was sent: 1 the same, 0
 * other, -1 not reported. */
static int reported_as(const struct ff802usb *f, uint32_t word)
{
	const struct ffusb_model *m = f->m;
	unsigned int reg = (word >> 16) & 0x7fff;
	if (reg >= m->room_reg && reg < (unsigned int)m->room_reg + m->room_n)
		reg += m->room_report - m->room_reg;
	if (!(f->reg_seen[reg / 8] & (1u << (reg % 8))))
		return -1;
	return f->reg_val[reg] == (word & 0xffff);
}

int ffusb_verify_finish(void *h)
{
	struct ff802usb *f = h;
	const struct ffusb_model *m = f->m;
	int round = ++f->verify_round, again = 0, differ = 0;
	bool resend = round < FFUSB_VERIFY_ROUNDS;
	int n_src = m->n_src_in + m->n_out;

	find_unit_changes(f);
	f->dump_asked = false;
	f->touched = false;
	for (int i = 0; i < OFM_N_DEV_CMD; i++) {
		if (!f->touched_cmd[i])
			continue;
		f->touched_cmd[i] = false;
		int same = reported_as(f, f->sent_cmd[i]);
		int w = followed_reg(m, (f->sent_cmd[i] >> 16) & 0x7fff);
		if (w >= FOLLOW_OUT && same == 1)
			f->followed[w].arrived = true;
		differ += same == 0;
		if (resend && (same == 0 || (same < 0 && round == 1))) {
			f->sent_cmd[i] = 0;       /* sync_mix sends it again */
			again++;
		}
	}
	for (int o = 0; o < m->n_out; o++) {
		if (f->touched_vol[o]) {
			f->touched_vol[o] = false;
			int same = reported_as(f, ffusb_vol_cmd(m, o, (int16_t)f->sent_vol[o]));
			if (m->autoset_reg && same == 1)
				f->followed[o].arrived = true;
			differ += same == 0;
			if (resend && (same == 0 || (same < 0 && round == 1))) {
				f->sent_vol[o] = UNSENT;
				again++;
			}
		}
		/* the mixer gains are not in the dump (and two outputs share a register on the UFX
		 * II, III and +): they go once more, unchecked */
		for (int k = 0; k < n_src; k++) {
			if (!f->touched_gain[o][k])
				continue;
			f->touched_gain[o][k] = false;
			if (resend && round == 1) {
				f->sent_gain[o][k] = UNSENT;
				again++;
			}
		}
	}
	if (!resend && differ)
		fprintf(stderr, "openface-mixer: %d settings still differ from what the interface "
			"reports after sending them again\n", differ);
	if (!again)
		f->verify_round = 0;
	return again;
}

void ffusb_take_sysex(void *h, const uint8_t *msg, size_t len)
{
	static struct ofm_shm scratch;   /* level packets aren't the point here */
	ff802usb_handle_sysex(msg, len, &((struct ff802usb *)h)->info, &scratch);
}

static int routes(void *h)
{
	return ((struct ff802usb *)h)->routes;
}

static int meters(void *h, struct ofm_shm *s)
{
	struct ff802usb *f = h;
	unsigned int replies = f->info.replies;
	seq_drain(f, s);
	if (f->info.replies != replies)
		clock_gettime(CLOCK_MONOTONIC, &f->last_reply);
	if (f->info.level_packets != f->seen_levels) {
		f->seen_levels = f->info.level_packets;
		clock_gettime(CLOCK_MONOTONIC, &f->last_levels);
	}

	/* the unit does not announce a clock source change, so read it back once it has settled
	 * (and not just from the dump at open, which comes before the source is set). Setting it
	 * also calls for a check, and one dump does for both: a second request would make the unit
	 * start the dump again. */
	bool clock_settled = ms_since(&f->clock_written) > CLOCK_READBACK_MS;
	if (f->clock_dump_due && clock_settled && !(ffusb_auto_verify && f->touched)) {
		f->clock_dump_due = false;
		ask_for_dump(f);
	}

	take_unit_changes(f, s);     /* before the check, which would send the old value again */

	/* compare and resend, once the settings have stopped changing */
	if (ffusb_auto_verify) {
		if (f->dump_asked) {
			if (dump_done(f)) {
				ffusb_verify_finish(f);
				take_unit_changes(f, s);
			}
		} else if (f->touched && ms_since(&f->last_sent) >= FFUSB_SETTLE_MS &&
			   (!f->clock_dump_due || clock_settled)) {
			int r = ffusb_verify_start(f);
			if (r < 0)
				return r;
			f->clock_dump_due = false;
		}
	}

	/* keep-alive and the next level request, as TotalMix for iPad and oscmix send them */
	uint8_t req[] = { 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x02, 0xf7 };
	int r = ffusb_port.write(f, req, sizeof(req));
	if (r == 0) {
		f->budget = FF802USB_MSG_LEN;
		r = write_reg(f, (uint32_t)FF802USB_REG_SERIAL << 16 | (f->serial++ & 0xf));
	}
	if (r < 0)
		return r;
	return ms_since(&f->last_levels) < LEVELS_TIMEOUT_MS ? 0 : -ETIMEDOUT;
}

/* snd-usb-audio names the card after the USB product string, "Fireface 802 (serial)". The
 * meter read also carries the keep-alive and takes in what the unit reports, so with no GUI it
 * only slows down to oscmix's rate, 10 a second. */
#define FFUSB_BACKEND(k, n, card_name, create_fn)	\
	{						\
		.key = k,				\
		.name = n,				\
		.out_node_card = card_name,		\
		.meter_us = 30000,			\
		.meter_idle_us = 100000,		\
		.create = create_fn,			\
		.destroy = destroy,			\
		.open = open_dev,			\
		.close = close_dev,			\
		.is_open = is_open,			\
		.status = status,			\
		.sync = sync_mix,			\
		.routes = routes,			\
		.meters = meters,			\
		.answered = answered,			\
	}

const struct ofm_backend ofm_backend_ff802usb =
	FFUSB_BACKEND("ff802usb", "Fireface 802 USB", "Fireface 802 (", create);
const struct ofm_backend ofm_backend_ucx2 =
	FFUSB_BACKEND("ucx2", "Fireface UCX II", "Fireface UCX II", create_ucx2);
const struct ofm_backend ofm_backend_ufx =
	FFUSB_BACKEND("ufx", "Fireface UFX", "Fireface UFX (", create_ufx);
const struct ofm_backend ofm_backend_ufx2 =
	FFUSB_BACKEND("ufx2", "Fireface UFX II", "Fireface UFX II", create_ufx2);
const struct ofm_backend ofm_backend_ufx3 =
	FFUSB_BACKEND("ufx3", "Fireface UFX III", "Fireface UFX III", create_ufx3);
const struct ofm_backend ofm_backend_ufxplus =
	FFUSB_BACKEND("ufxplus", "Fireface UFX+", "Fireface UFX+", create_ufxplus);
