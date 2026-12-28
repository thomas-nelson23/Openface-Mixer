/* Unit test for the Fireface 802 and UCX II USB (Class Compliant) SysEx encoding and decoding,
 * and for what the backends send: a fake port records the messages (no device needed). */
#include <errno.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <sound/asequencer.h>

#include "../engine/backend.h"
#include "../engine/digiface_usb.h"   /* DFU_STATE_* */
#include "../engine/fireface_fw.h"
#include "../engine/fireface_usb.h"

static int failed;

static void check(const char *what, long got, long want)
{
	if (got != want) {
		fprintf(stderr, "%s = 0x%lx, want 0x%lx\n", what, got, want);
		failed = 1;
	}
}

static void check_bytes(const char *what, const uint8_t *got, const uint8_t *want, size_t n)
{
	if (memcmp(got, want, n) != 0) {
		fprintf(stderr, "%s:", what);
		for (size_t i = 0; i < n; i++)
			fprintf(stderr, " %02x", got[i]);
		fprintf(stderr, "\n");
		failed = 1;
	}
}

static void put_word(uint8_t *p, uint32_t w)
{
	for (int i = 0; i < 5; i++)
		p[i] = (uint8_t)((w >> (7 * i)) & 0x7f);
}

/* ---------- what the backends send, to a fake port ---------- */

#define MAX_SENT 20000

static struct {
	int subid;
	uint32_t word;         /* a register write's word, with its parity bit */
} sent[MAX_SENT];
static int n_sent;
static long port_room;         /* what the MIDI output buffer can take */
static int port_err;           /* what every write answers (0 = sent) */
static bool keepalives_apart;  /* count keep-alives in n_primers, not in sent[] */
static int n_primers;          /* keep-alives counted apart */

static int fake_write(struct ff802usb *f, const uint8_t *msg, size_t len)
{
	if (port_err)
		return port_err;
	uint32_t word = 0;
	for (int i = 0; len == FF802USB_MSG_LEN && i < 5; i++)
		word |= (uint32_t)msg[6 + i] << (7 * i);
	if (keepalives_apart && msg[5] == 0 && (word >> 16 & 0x7fff) == FF802USB_REG_SERIAL) {
		n_primers++;
		return 0;
	}
	if (n_sent < MAX_SENT) {
		sent[n_sent].subid = msg[5];
		sent[n_sent].word = word;
	}
	n_sent++;
	return 0;
}

static long fake_room(struct ff802usb *f)
{
	return port_room;
}

/* Sends until a sync has nothing left, with room for per_tick messages each time. Returns the
 * number of sync calls. */
static int send_all(const struct ofm_backend *be, void *h, struct ofm_shm *s, bool full,
		    int per_tick)
{
	int calls = 0;
	port_room = per_tick * FF802USB_MSG_LEN + FF802USB_MSG_LEN - 1;
	for (int before = -1; n_sent != before && calls < MAX_SENT; calls++, full = false) {
		before = n_sent;
		int primers = n_primers;
		check("sync", be->sync(h, s, full), 0);
		check("no more than the buffer takes",
		      n_sent - before + n_primers - primers <= per_tick, 1);
		check("a group starts with a keep-alive when there is room for it",
		      n_primers - primers, n_sent > before && per_tick > 1);
	}
	check("the send comes to an end", calls < MAX_SENT, 1);
	return calls;
}

static void check_sends(const struct ofm_backend *be, const struct ffusb_model *m)
{
	static struct ofm_shm s;
	static uint32_t whole[MAX_SENT];
	const int n_src = m->n_src_in + m->n_out;
	const int full = m->n_out * n_src + m->n_out + 3;   /* crosspoints, volumes, 3 settings */
	void *h = be->create();

	memset(&s, 0, sizeof(s));
	s.gain[0][OFM_N_IN] = 1.0f;          /* playback 1 to output 1 */
	s.gain[1][2] = 0.5f;                 /* input 3 to output 2 */
	s.gain[2][0] = 1.0f;                 /* into a muted output */
	if (!m->mixer_v2)
		s.gain[3][OFM_N_IN - 1] = 1.0f;  /* a source the interface doesn't have */
	s.out_gain[0] = s.out_gain[1] = s.out_gain[3] = 1.0f;
	s.dev_cmd[0] = 0x3d200001;           /* three settings, with unused slots between */
	s.dev_cmd[7] = 0x00410123;
	s.dev_cmd[OFM_N_DEV_CMD - 1] = 0x00420001;

	/* the first sync after open: every crosspoint, each output's volume after its crosspoints,
	 * then the settings in slot order. The unit can't be asked what it has. */
	keepalives_apart = true;
	n_sent = n_primers = 0;
	port_room = 1 << 20;
	check("first sync", be->sync(h, &s, true), 0);
	check("everything sent", n_sent, full);
	check("after one keep-alive first (issue #90)", n_primers, 1);
	check("first: input 1 to output 1, off", sent[0].word,
	      ff802_parity(ffusb_mix_cmd(m, 0, 0, 0.0f)));
	check("playback 1 to output 1", sent[m->n_src_in].word,
	      ff802_parity(ffusb_mix_cmd(m, 0, m->n_src_in, 1.0f)));
	check("output 1 volume after its crosspoints", sent[n_src].word,
	      ff802_parity(ffusb_vol_cmd(m, 0, 0)));
	check("input 3 to output 2", sent[n_src + 1 + 2].word,
	      ff802_parity(ffusb_mix_cmd(m, 1, 2, 0.5f)));
	check("a muted output's crosspoints are off", sent[2 * (n_src + 1)].word,
	      ff802_parity(ffusb_mix_cmd(m, 2, 0, 0.0f)));
	check("and its volume at the bottom", sent[2 * (n_src + 1) + n_src].word,
	      ff802_parity(ffusb_vol_cmd(m, 2, -650)));
	check("settings last, in slot order", sent[full - 3].word, ff802_parity(0x3d200001));
	check("last setting", sent[full - 1].word, ff802_parity(0x00420001));
	check("routes", be->routes(h), 2);
	for (int i = 0; i < full; i++) {
		check("all register writes", sent[i].subid, 0);
		whole[i] = sent[i].word;
	}

	/* nothing changed: nothing is sent */
	n_sent = n_primers = 0;
	check("idle sync", be->sync(h, &s, false), 0);
	check("idle sync is silent", n_sent + n_primers, 0);

	/* a changed gain, a changed setting: just those */
	s.gain[1][2] = 1.0f;
	s.dev_cmd[7] = 0x00410124;
	check("change", be->sync(h, &s, false), 0);
	check("two writes", n_sent, 2);
	check("the crosspoint", sent[0].word, ff802_parity(ffusb_mix_cmd(m, 1, 2, 1.0f)));
	check("the setting", sent[1].word, ff802_parity(0x00410124));

	/* muting an output switches its crosspoints off, then lowers its volume */
	n_sent = 0;
	s.out_gain[0] = 0.0f;
	check("mute", be->sync(h, &s, false), 0);
	check("crosspoint and volume", n_sent, 2);
	check("crosspoint off first", sent[0].word,
	      ff802_parity(ffusb_mix_cmd(m, 0, m->n_src_in, 0.0f)));
	check("then the volume", sent[1].word, ff802_parity(ffusb_vol_cmd(m, 0, -650)));
	check("one route left", be->routes(h), 1);

	/* a write that fails is reported and sent again by the next sync */
	n_sent = 0;
	s.out_gain[0] = 1.0f;
	port_err = -ETIMEDOUT;
	check("port does not take it", be->sync(h, &s, false), -ETIMEDOUT);
	port_err = 0;
	check("retry", be->sync(h, &s, false), 0);
	check("both writes went out", n_sent, 2);
	s.gain[1][2] = 0.5f;
	s.dev_cmd[7] = 0x00410123;

	/* The MIDI output buffer drops what does not fit, so a sync sends only what it has room
	 * for and the next ones carry on: the full resend after a reconnect arrives whole, each
	 * message once and in the same order, however small the buffer is. */
	for (int per_tick = 1; per_tick <= 300; per_tick += 23) {
		n_sent = 0;
		int calls = send_all(be, h, &s, true, per_tick);
		check("the whole resend", n_sent, full);
		int each = per_tick > 1 ? per_tick - 1 : 1;     /* a keep-alive takes one place */
		check("ticks it took", calls, (full + each - 1) / each + 1);
		for (int i = 0; i < full && i < n_sent; i++)
			if (sent[i].word != whole[i]) {
				check("same messages in the same order", sent[i].word, whole[i]);
				break;
			}
	}
	/* no room at all: nothing goes out, nothing is lost */
	n_sent = 0;
	port_room = FF802USB_MSG_LEN - 1;
	n_primers = 0;
	check("full buffer", be->sync(h, &s, true), 0);
	check("nothing sent into a full buffer", n_sent + n_primers, 0);
	check("then everything", (send_all(be, h, &s, false, 500), n_sent), full);
	/* a change during a resend goes out in its place, not ahead of what waits before it */
	n_sent = 0;
	port_room = 10 * FF802USB_MSG_LEN;
	check("resend starts", be->sync(h, &s, true), 0);
	s.dev_cmd[0] = 0x3d200002;
	send_all(be, h, &s, false, 500);
	check("the resend with the change", n_sent, full);
	check("the changed setting in its slot", sent[full - 3].word, ff802_parity(0x3d200002));

	/* the meter read asks for the levels and sends the keep-alive, counting 0 to 15 */
	keepalives_apart = false;
	n_sent = 0;
	for (int i = 0; i < 17; i++)
		check("no levels have come", be->meters(h, &s), -ETIMEDOUT);
	check("two messages a read", n_sent, 34);
	check("the level request", sent[0].subid, 2);
	check("then the keep-alive", sent[1].word, ff802_parity((uint32_t)FF802USB_REG_SERIAL << 16));
	check("counting up", sent[31].word, ff802_parity((uint32_t)FF802USB_REG_SERIAL << 16 | 15));
	check("and around", sent[33].word, ff802_parity((uint32_t)FF802USB_REG_SERIAL << 16));
	/* the keep-alive ahead of a group is the last one again */
	n_sent = 0;
	s.dev_cmd[7] = 0x00410125;
	check("a change after the meter reads", be->sync(h, &s, false), 0);
	check("a keep-alive and the change", n_sent, 2);
	check("the last keep-alive once more", sent[0].word,
	      ff802_parity((uint32_t)FF802USB_REG_SERIAL << 16 | 0));
	check("then the change", sent[1].word, ff802_parity(0x00410125));
	s.dev_cmd[7] = 0x00410123;
	be->destroy(h);
}

/* A register dump from the unit: words (reg << 16) | value. */
static size_t dump_msg(uint8_t *msg, const uint32_t *words, size_t n)
{
	static const uint8_t head[] = { 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x00 };
	memcpy(msg, head, sizeof(head));
	for (size_t i = 0; i < n; i++)
		put_word(msg + 6 + 5 * i, ff802_parity(words[i]));
	msg[6 + 5 * n] = 0xf7;
	return 7 + 5 * n;
}

/* Compare and resend (issue #90): after the settings, the unit's dump is compared with them. */
static void check_verify(const struct ofm_backend *be, const struct ffusb_model *m)
{
	static struct ofm_shm s;
	static uint32_t words[OFM_N_OUT + 8];
	static uint8_t msg[7 + 5 * (OFM_N_OUT + 8)];
	const int n_src = m->n_src_in + m->n_out;
	void *h = be->create();
	size_t n;

	memset(&s, 0, sizeof(s));
	for (int o = 0; o < m->n_out; o++)
		s.out_gain[o] = 1.0f;
	s.gain[0][0] = 1.0f;
	s.dev_cmd[0] = 0x3d200001;           /* reported back as sent */
	s.dev_cmd[1] = 0x00410123;           /* reported back as something else: lost */
	s.dev_cmd[2] = 0x00420001;           /* not in the dump */
	keepalives_apart = true;
	port_room = 1 << 20;
	check("verify: first sync", be->sync(h, &s, true), 0);

	/* the dump: the volumes and two of the settings */
	n = 0;
	for (int o = 0; o < m->n_out; o++)
		words[n++] = ffusb_vol_cmd(m, o, 0);
	words[n++] = 0x3d200001;
	words[n++] = 0x00410000;
	n_sent = 0;
	check("verify: dump asked for", ffusb_verify_start(h), 0);
	check("verify: one message", n_sent, 1);
	check("verify: the dump request", sent[0].word, ff802_parity(m->dump));
	ffusb_take_sysex(h, msg, dump_msg(msg, words, n));
	check("verify: the lost and the unreported setting, and every gain once more",
	      ffusb_verify_finish(h), 2 + m->n_out * n_src);
	n_sent = 0;
	send_all(be, h, &s, false, 500);
	check("verify: they go again", n_sent, 2 + m->n_out * n_src);
	check("verify: nothing else goes", (n_sent = 0, be->sync(h, &s, false), n_sent), 0);

	/* the second check: the lost one arrived; what the dump doesn't have isn't sent a third
	 * time, nor are the gains */
	words[n - 1] = 0x00410123;
	ffusb_verify_start(h);
	ffusb_take_sysex(h, msg, dump_msg(msg, words, n));
	check("verify: all there now", ffusb_verify_finish(h), 0);
	check("verify: nothing left to check", (n_sent = 0, be->sync(h, &s, false), n_sent), 0);

	/* a register the unit keeps reporting otherwise: sent again twice, then left */
	s.dev_cmd[1] = 0x00410124;
	be->sync(h, &s, false);
	words[n - 1] = 0x00410000;
	for (int round = 1; round <= 3; round++) {
		ffusb_verify_start(h);
		ffusb_take_sysex(h, msg, dump_msg(msg, words, n));
		check("verify: resends a differing setting twice", ffusb_verify_finish(h),
		      round < 3);
		be->sync(h, &s, false);
	}
	check("verify: then gives up", (n_sent = 0, ffusb_verify_start(h), ffusb_verify_finish(h)), 0);
	be->destroy(h);
}

/* The time the backend sees: it stands still until a test moves it. */
static long clock_ms = 100000;

int clock_gettime(clockid_t id, struct timespec *t)
{
	(void)id;
	t->tv_sec = clock_ms / 1000;
	t->tv_nsec = clock_ms % 1000 * 1000000;
	return 0;
}

/* Meter reads for ms, one every step ms, as the engine does them. Returns how many register
 * dumps the backend asked for meanwhile. */
static int read_meters(const struct ofm_backend *be, void *h, const struct ffusb_model *m,
		       int ms, int step)
{
	static struct ofm_shm levels;
	int dumps = 0;
	for (int t = 0; t < ms; t += step) {
		clock_ms += step;
		n_sent = 0;
		be->meters(h, &levels);
		for (int i = 0; i < n_sent; i++)
			dumps += sent[i].subid == 0 && sent[i].word == ff802_parity(m->dump);
	}
	return dumps;
}

/* The unit reports these registers. */
static void reports(void *h, const uint32_t *words, size_t n)
{
	uint8_t msg[7 + 5 * 8];
	ffusb_take_sysex(h, msg, dump_msg(msg, words, n));
}

/* How many settings the next sync sends. */
static int sends(const struct ofm_backend *be, void *h, struct ofm_shm *s)
{
	n_sent = 0;
	be->sync(h, s, false);
	return n_sent;
}

/* The timed check: it waits for the whole dump, which the unit sends in parts. */
static void check_dump_wait(const struct ofm_backend *be, const struct ffusb_model *m)
{
	static struct ofm_shm s;
	const uint32_t first = 0x00410123, second = 0x00420001, end = 0x2fc00000;
	const uint32_t clock = (uint32_t)m->clock_reg << 16 | 1;
	void *h = be->create();

	memset(&s, 0, sizeof(s));
	keepalives_apart = true;
	port_room = 1 << 20;
	be->sync(h, &s, true);
	ffusb_verify_start(h);
	for (int round = 0; round < 2; round++) {       /* the volumes and gains are done with */
		ffusb_verify_finish(h);
		be->sync(h, &s, false);
	}
	ffusb_verify_finish(h);
	check("dump wait: a clean start", sends(be, h, &s), 0);
	ffusb_auto_verify = true;

	s.dev_cmd[0] = first;
	s.dev_cmd[1] = second;
	check("dump wait: two settings", sends(be, h, &s), 2);
	check("dump wait: not before they settle", read_meters(be, h, m, 900, 100), 0);
	check("dump wait: then one dump", read_meters(be, h, m, 100, 100), 1);
	if (m->dump_end) {
		/* the end of an older dump, still on its way when this one was asked for */
		reports(h, &end, 1);
		read_meters(be, h, m, 100, 100);
	}
	/* the parts come with the keep-alives, 2.4 s in all: no judging before the last one */
	for (int part = 0; part < 6; part++) {
		if (part == 1)
			reports(h, &first, 1);
		else
			reports(h, &(uint32_t){ 0x10000000 + ((uint32_t)part << 16) }, 1);
		check("dump wait: no second request", read_meters(be, h, m, 400, 100), 0);
		check("dump wait: nothing resent halfway", sends(be, h, &s), 0);
	}
	reports(h, &second, 1);
	if (m->dump_end)
		reports(h, &end, 1);
	check("dump wait: no more dumps", read_meters(be, h, m, 3000, 100), 0);
	check("dump wait: all there, nothing resent", sends(be, h, &s), 0);

	/* a lost setting goes again as soon as the dump is over */
	s.dev_cmd[0] = first + 1;
	check("dump wait: a change", sends(be, h, &s), 1);
	check("dump wait: its dump", read_meters(be, h, m, 1300, 100), 1);
	reports(h, &first, 1);
	if (m->dump_end)
		reports(h, &end, 1);
	read_meters(be, h, m, m->dump_end ? 100 : FFUSB_DUMP_QUIET_MS + 100, 100);
	check("dump wait: the lost one goes again", sends(be, h, &s), 1);
	check("dump wait: and is checked again", read_meters(be, h, m, 1300, 100), 1);
	reports(h, &(uint32_t){ first + 1 }, 1);
	if (m->dump_end)
		reports(h, &end, 1);
	read_meters(be, h, m, 1000, 100);
	check("dump wait: arrived", sends(be, h, &s), 0);

	/* a dump that doesn't come: after the timeout the setting goes once more */
	s.dev_cmd[0] = first + 2;
	sends(be, h, &s);
	check("no dump: asked for once", read_meters(be, h, m, FFUSB_DUMP_TIMEOUT_MS + 900, 100), 1);
	check("no dump: still waiting", sends(be, h, &s), 0);
	read_meters(be, h, m, 100, 100);
	check("no dump: sent once more", sends(be, h, &s), 1);
	read_meters(be, h, m, FFUSB_DUMP_TIMEOUT_MS + 1000, 100);
	check("no dump: and then left", sends(be, h, &s), 0);

	/* the clock source is read back with the dump of the check, not with one of its own */
	s.dev_cmd[2] = clock;
	check("clock: set", sends(be, h, &s), 1);
	check("clock: not before it has settled", read_meters(be, h, m, 1500, 100), 0);
	check("clock: one dump", read_meters(be, h, m, 1000, 100), 1);
	reports(h, &clock, 1);
	if (m->dump_end)
		reports(h, &end, 1);
	check("clock: and no other", read_meters(be, h, m, 6000, 100), 0);
	check("clock: nothing resent", sends(be, h, &s), 0);
	ffusb_auto_verify = false;
	be->destroy(h);
}

/* UCX II: Room EQ is written from 0x3400 on and reported from 0x35d0 on. The addresses overlap:
 * where output 15's settings are written, the unit reports output 1's. */
static void check_room_eq(void)
{
	const struct ofm_backend *be = &ofm_backend_ucx2;
	static struct ofm_shm s;
	void *h = be->create();

	memset(&s, 0, sizeof(s));
	keepalives_apart = true;
	port_room = 1 << 20;
	be->sync(h, &s, true);
	ffusb_verify_start(h);
	for (int round = 0; round < 2; round++) {
		ffusb_verify_finish(h);
		be->sync(h, &s, false);
	}
	ffusb_verify_finish(h);

	/* cupakm's case: band 6 of output 15 from +6 to 0 dB, and the message is lost */
	s.dev_cmd[0] = 0x35d20000;
	check("room EQ: set", sends(be, h, &s), 1);
	ffusb_verify_start(h);
	reports(h, (uint32_t[]){ 0x35d20000, 0x37a2003c }, 2);
	check("room EQ: a loss on output 15 is seen", ffusb_verify_finish(h), 1);
	check("room EQ: and goes again", sends(be, h, &s), 1);
	ffusb_verify_start(h);
	reports(h, (uint32_t[]){ 0x35d2000b, 0x37a20000 }, 2);
	check("room EQ: output 1's setting there is no difference", ffusb_verify_finish(h), 0);

	/* the first and the last register, and the ones just outside */
	s.dev_cmd[0] = 0x34000001;
	s.dev_cmd[1] = 0x367f0002;
	s.dev_cmd[2] = 0x33ff0003;
	s.dev_cmd[3] = 0x36800004;
	check("room EQ: the edges", sends(be, h, &s), 4);
	ffusb_verify_start(h);
	reports(h, (uint32_t[]){ 0x34000009, 0x367f0009, 0x35d00001, 0x384f0002, 0x33ff0003,
				 0x36800004 }, 6);
	check("room EQ: each compared at its own address", ffusb_verify_finish(h), 0);
	be->destroy(h);
}

/* ---------- changes made on the unit ---------- */

#define VOL(o, v)   ((uint32_t)(0x0500 + 0x40 * (o)) << 16 | (uint16_t)(v))
#define AUTO(i, on) ((uint32_t)(0x40 * (i) + 0x0a) << 16 | (on))
#define DUMP_END    0x2fc00000u

/* Meter reads for ms, as the engine does them with a window open, and a sync after each as its
 * tick. Returns the settings sent, without dump requests and keep-alives. */
static int run_unit(void *h, struct ofm_shm *s, int ms)
{
	int settings = 0;
	for (int t = 0; t < ms; t += 20) {
		clock_ms += 20;
		n_sent = 0;
		ofm_backend_ucx2.meters(h, s);
		ofm_backend_ucx2.sync(h, s, false);
		for (int i = 0; i < n_sent && i < MAX_SENT; i++)
			settings += sent[i].subid == 0 &&
				    sent[i].word != ff802_parity(ucx2usb_model.dump);
	}
	return settings;
}

/* The unit's answer to a dump request: volumes of outputs 1 and 2, Autoset of inputs 1 and 2. */
static void unit_dump(void *h, int vol1, int vol2, int auto1, int auto2)
{
	reports(h, (uint32_t[]){ AUTO(0, auto1), AUTO(1, auto2), VOL(0, vol1), VOL(1, vol2) }, 4);
	reports(h, &(uint32_t){ DUMP_END }, 1);
}

static int16_t unit_val(const struct ofm_shm *s, int slot)
{
	return (int16_t)s->unit[slot];
}

static bool unit_pending(const struct ofm_shm *s, int slot)
{
	return s->unit[slot] != s->unit_ack[slot];
}

/* A connected unit that has the mix: outputs 1/2 at 0 dB, Autoset off, everything checked. */
static void *unit_with_mix(struct ofm_shm *s, bool linked)
{
	void *h = ofm_backend_ucx2.create();
	memset(s, 0, sizeof(*s));
	s->out_gain[0] = s->out_gain[1] = 1.0f;
	s->gain[0][0] = 1.0f;
	s->dev_cmd[0] = 0x00020000u | linked;
	s->dev_cmd[1] = AUTO(0, 0);
	s->dev_cmd[2] = AUTO(1, 0);
	port_room = 1 << 20;
	ofm_backend_ucx2.sync(h, s, true);
	for (int check = 0; check < 2; check++) {
		run_unit(h, s, 1300);                   /* settles; a dump is asked for */
		unit_dump(h, 0, 0, 0, 0);
		run_unit(h, s, 40);
	}
	run_unit(h, s, 6000);
	check("unit: a clean start", run_unit(h, s, 3000), 0);
	for (int i = 0; i < OFM_N_UNIT; i++)
		check("unit: nothing taken for a change", s->unit[i], 0);
	return h;
}

static void check_unit_connect(void)
{
	static struct ofm_shm s;
	const struct ofm_backend *be = &ofm_backend_ucx2;
	void *h = be->create();

	/* the unit has other levels than the saved mix: they never get into the mix, whether they
	 * are reported before the mix is sent, while it is or after it */
	memset(&s, 0, sizeof(s));
	s.out_gain[0] = s.out_gain[1] = 1.0f;
	s.dev_cmd[1] = AUTO(0, 1);
	port_room = 1 << 20;
	reports(h, (uint32_t[]){ VOL(0, -300), VOL(0, -300), AUTO(0, 0) }, 3);
	be->meters(h, &s);
	n_sent = 0;
	be->sync(h, &s, true);
	bool found = false;
	for (int i = 0; i < n_sent; i++)
		found |= sent[i].word == ff802_parity(VOL(0, 0));
	check("connect: the saved level goes out", found, 1);
	run_unit(h, &s, 1300);                          /* the check's dump is on its way */
	reports(h, (uint32_t[]){ VOL(0, -300), VOL(1, 0), AUTO(0, 0) }, 3);     /* both were lost */
	reports(h, &(uint32_t){ DUMP_END }, 1);
	check("connect: what was lost goes again", run_unit(h, &s, 20) >= 2, 1);
	check("connect: and is not a change", s.unit[0] | s.unit[OFM_UNIT_VOLUMES], 0);
	be->destroy(h);
}

static void check_unit_changes(void)
{
	static struct ofm_shm s;
	const int A1 = OFM_UNIT_VOLUMES;
	void *h = unit_with_mix(&s, false);

	/* the knob: taken over, passed on, and nothing sent back */
	reports(h, &(uint32_t){ VOL(0, -10) }, 1);
	reports(h, &(uint32_t){ VOL(0, -123) }, 1);
	check("knob: nothing sent back", run_unit(h, &s, 60), 0);
	check("knob: passed on", unit_pending(&s, 0) && unit_val(&s, 0) == -123, 1);
	/* the window writes an older level, or the user moves another fader, before it has it */
	s.out_gain[0] = s.out_gain[1] = powf(10.0f, -1.0f / 20);
	check("knob: an older level from the window is not sent", run_unit(h, &s, 60), 0);
	s.out_gain[0] = s.out_gain[1] = powf(10.0f, -12.3f / 20);
	s.unit_ack[0] = s.unit[0];
	check("knob: nor is its own", run_unit(h, &s, 700), 0);

	/* the other side of the pair is checked, and set if the unit didn't move it along */
	check("knob: the other side is left alone at first", run_unit(h, &s, 400), 0);
	unit_dump(h, -123, 0, 0, 0);
	check("knob: then set, as it had stayed behind", run_unit(h, &s, 20), 1);
	run_unit(h, &s, 1300);
	unit_dump(h, -123, -123, 0, 0);
	check("knob: done", run_unit(h, &s, 6000), 0);

	/* a fader in the app: later, so it wins */
	s.out_gain[0] = s.out_gain[1] = 1.0f;
	check("fader: sent", run_unit(h, &s, 20), 2);
	/* a report of the old level that crossed it */
	reports(h, &(uint32_t){ VOL(0, -123) }, 1);
	check("fader: stays", run_unit(h, &s, 900), 0);
	check("fader: a crossing report is no change", unit_pending(&s, 0), 0);
	/* the unit never got it: the check sends it again, and it isn't taken for a knob turn */
	run_unit(h, &s, 400);
	unit_dump(h, -123, 0, 0, 0);
	check("lost: sent again", run_unit(h, &s, 20), 1);
	check("lost: not taken for a change", unit_pending(&s, 0), 0);
	/* a knob turn during the next check comes on top of the dump's own line: taken over */
	run_unit(h, &s, 1300);
	reports(h, (uint32_t[]){ VOL(0, 0), VOL(1, 0), VOL(0, -50) }, 3);
	reports(h, &(uint32_t){ DUMP_END }, 1);
	check("knob during a check: not set back", run_unit(h, &s, 400), 0);
	check("knob during a check: passed on", unit_val(&s, 0), -50);
	s.out_gain[0] = s.out_gain[1] = powf(10.0f, -5.0f / 20);
	s.unit_ack[0] = s.unit[0];
	run_unit(h, &s, 1300);
	unit_dump(h, -50, -50, 0, 0);
	check("knob during a check: done", run_unit(h, &s, 6000), 0);

	/* the knob right after a fader: once it is clear that it isn't the fader's own echo */
	s.out_gain[0] = s.out_gain[1] = powf(10.0f, -6.0f / 20);
	run_unit(h, &s, 20);
	reports(h, &(uint32_t){ VOL(0, -90) }, 1);
	check("knob after a fader: waits", (run_unit(h, &s, 200), unit_pending(&s, 0)), 0);
	check("knob after a fader: wins", (run_unit(h, &s, 200), unit_val(&s, 0)), -90);
	s.out_gain[0] = s.out_gain[1] = powf(10.0f, -9.0f / 20);
	s.unit_ack[0] = s.unit[0];
	/* had the unit taken the fader last after all, the check would bring both in line */
	run_unit(h, &s, 1300);
	unit_dump(h, -60, -60, 0, 0);
	check("knob after a fader: both sides in line", run_unit(h, &s, 20), 2);
	run_unit(h, &s, 1300);
	unit_dump(h, -90, -90, 0, 0);
	check("knob after a fader: done", run_unit(h, &s, 6000), 0);
	/* a drag that the unit echoes step by step isn't a knob turn, also with echoes missing */
	for (int v = -89; v < -80; v++) {
		s.out_gain[0] = s.out_gain[1] = powf(10.0f, v / 200.0f);
		run_unit(h, &s, 20);
		if (v > -86)
			reports(h, (uint32_t[]){ VOL(0, v - 3), VOL(1, v - 3) }, 2);
	}
	reports(h, (uint32_t[]){ VOL(0, -83), VOL(0, -82), VOL(0, -81) }, 3);
	run_unit(h, &s, 1300);
	check("drag: its echo is no change", unit_pending(&s, 0), 0);
	unit_dump(h, -81, -81, 0, 0);
	check("drag: done", run_unit(h, &s, 6000), 0);

	/* a knob turn whose report was lost shows up in the next check */
	s.dev_cmd[3] = 0x00410001;
	run_unit(h, &s, 1300);
	reports(h, &(uint32_t){ 0x00410001 }, 1);
	unit_dump(h, -200, -200, 0, 0);
	check("lost report: not set back", run_unit(h, &s, 60), 0);
	check("lost report: passed on", unit_val(&s, 0), -200);
	s.out_gain[0] = s.out_gain[1] = 0.1f;
	s.unit_ack[0] = s.unit[0];

	/* Autoset, on a pair that isn't linked */
	reports(h, &(uint32_t){ AUTO(0, 1) }, 1);
	check("autoset: nothing sent back", run_unit(h, &s, 60), 0);
	check("autoset: passed on", unit_pending(&s, A1) && unit_val(&s, A1) == 1, 1);
	check("autoset: not for the other input", unit_pending(&s, A1 + 1), 0);
	s.dev_cmd[1] = AUTO(0, 1);
	s.unit_ack[A1] = s.unit[A1];
	check("autoset: nor when the window has it", run_unit(h, &s, 60), 0);

	/* values the registers can't have */
	reports(h, (uint32_t[]){ VOL(0, 61), AUTO(1, 2), VOL(2, -651) }, 3);
	run_unit(h, &s, 60);
	check("nonsense is left out", unit_pending(&s, 0) || unit_pending(&s, 1) ||
	      unit_pending(&s, A1 + 1), 0);

	/* no window: the change stays with the engine, also when the unit is unplugged */
	reports(h, (uint32_t[]){ VOL(0, -321), AUTO(1, 1) }, 2);
	run_unit(h, &s, 60);
	n_sent = 0;
	ofm_backend_ucx2.sync(h, &s, true);
	bool vol1 = false, vol2 = false, old = false, autoset = false;
	for (int i = 0; i < n_sent; i++) {
		vol1 |= sent[i].word == ff802_parity(VOL(0, -321));
		vol2 |= sent[i].word == ff802_parity(VOL(1, -321));
		old |= sent[i].word == ff802_parity(VOL(0, -200));
		autoset |= sent[i].word == ff802_parity(AUTO(1, 1));
	}
	check("no window: the change is what goes out again", vol1 && vol2 && autoset && !old, 1);
	ofm_backend_ucx2.destroy(h);

	/* and for the next engine */
	h = ofm_backend_ucx2.create();
	n_sent = 0;
	ofm_backend_ucx2.sync(h, &s, true);
	vol1 = false;
	for (int i = 0; i < n_sent; i++)
		vol1 |= sent[i].word == ff802_parity(VOL(0, -321));
	check("next engine: has it too", vol1, 1);
	ofm_backend_ucx2.destroy(h);
}

/* Autoset lowers the gain by itself, a step at a time. The old gain must not come back, with the
 * next connect least of all (cupakm, issue #90). */
static void check_unit_autoset_gain(void)
{
	static struct ofm_shm s;
	const uint32_t gain = 0x0008u << 16;
	void *h = unit_with_mix(&s, false);

	s.dev_cmd[4] = gain | 750;
	run_unit(h, &s, 500);                           /* the user turned it up */
	for (int v = 745; v >= 730; v -= 5) {
		reports(h, &(uint32_t){ gain | (uint32_t)v }, 1);
		check("autoset gain: nothing sent back", run_unit(h, &s, 40), 0);
	}
	check("autoset gain: passed on", unit_val(&s, OFM_UNIT_GAINS), 730);
	check("autoset gain: not for the other input", s.unit[OFM_UNIT_GAINS + 1], 0);
	/* no check sends the old one again either, though it had only just been set */
	run_unit(h, &s, 1300);
	reports(h, &(uint32_t){ gain | 730 }, 1);
	unit_dump(h, 0, 0, 0, 0);
	check("autoset gain: the check leaves it", run_unit(h, &s, 6000), 0);

	for (int window = 0; window < 2; window++) {
		if (window) {
			s.dev_cmd[4] = gain | 730;
			s.unit_ack[OFM_UNIT_GAINS] = s.unit[OFM_UNIT_GAINS];
			check("autoset gain: the window has it", run_unit(h, &s, 60), 0);
		}
		n_sent = 0;
		ofm_backend_ucx2.sync(h, &s, true);
		bool low = false, high = false;
		for (int i = 0; i < n_sent; i++) {
			low |= sent[i].word == ff802_parity(gain | 730);
			high |= sent[i].word == ff802_parity(gain | 750);
		}
		check("autoset gain: a connect sends the lower one", low && !high, 1);
	}
	ofm_backend_ucx2.destroy(h);
}

static void check_unit_off(void)
{
	static struct ofm_shm s;
	const struct ofm_backend *be = &ofm_backend_ucx2;
	void *h = unit_with_mix(&s, true);

	/* a linked input pair has one Autoset */
	reports(h, &(uint32_t){ AUTO(0, 1) }, 1);
	run_unit(h, &s, 60);
	check("linked: both inputs", unit_val(&s, OFM_UNIT_VOLUMES) == 1 &&
	      unit_val(&s, OFM_UNIT_VOLUMES + 1) == 1, 1);

	/* turned down all the way: off, in the mix too; and up again */
	check("off: routes before", be->routes(h), 1);
	reports(h, &(uint32_t){ VOL(0, -650) }, 1);
	run_unit(h, &s, 60);
	check("off: the output's sends go to zero", be->routes(h), 0);
	reports(h, &(uint32_t){ VOL(0, -400) }, 1);
	run_unit(h, &s, 60);
	check("off: and come back", be->routes(h), 1);

	/* muted in the app: turning the knob doesn't open it, and once the window has turned the
	 * change down the unit goes back to off */
	s.out_gain[0] = s.out_gain[1] = 0.0f;
	s.unit_ack[0] = s.unit[0];
	run_unit(h, &s, 1300);
	unit_dump(h, -650, -650, 1, 1);
	run_unit(h, &s, 6000);
	reports(h, &(uint32_t){ VOL(0, -100) }, 1);
	run_unit(h, &s, 60);
	check("muted: passed on", unit_val(&s, 0), -100);
	check("muted: stays silent", be->routes(h), 0);
	s.unit_ack[0] = s.unit[0];
	check("muted: and off again", run_unit(h, &s, 20), 2);

	/* the app's own value for every level is the register's, so nothing goes back and forth */
	int off = 0;
	for (int v = -649; v <= 60; v++)
		off += ff802_out_vol((float)pow(10.0, v / 10.0 / 20.0)) != v;
	check("every level survives the way through the app", off, 0);
	be->destroy(h);
}

/* The other models are not followed (their volume registers' reports were never looked at). */
static void check_unit_others(void)
{
	static struct ofm_shm s;
	const struct ofm_backend *be = &ofm_backend_ff802usb;
	void *h = be->create();
	memset(&s, 0, sizeof(s));
	s.out_gain[0] = 1.0f;
	port_room = 1 << 20;
	be->sync(h, &s, true);
	clock_ms += 500;
	reports(h, &(uint32_t){ 0x1e000000u | (uint16_t)-100 }, 1);
	be->meters(h, &s);
	check("802: no change taken", s.unit[0], 0);
	be->destroy(h);
}

int main(void)
{
	uint8_t msg[FF802USB_MSG_LEN];

	ffusb_port = (struct ffusb_port){ fake_write, fake_room };
	ffusb_auto_verify = false;      /* checked on its own, without waiting for the clock */
	check_sends(&ofm_backend_ff802usb, &ff802usb_model);
	check_sends(&ofm_backend_ucx2, &ucx2usb_model);
	check_sends(&ofm_backend_ufx, &ufxusb_model);
	check_sends(&ofm_backend_ufx2, &ufx2usb_model);
	check_sends(&ofm_backend_ufx3, &ufx3usb_model);
	check_sends(&ofm_backend_ufxplus, &ufxplususb_model);
	check_verify(&ofm_backend_ff802usb, &ff802usb_model);
	check_verify(&ofm_backend_ucx2, &ucx2usb_model);
	check_verify(&ofm_backend_ufx3, &ufx3usb_model);
	check_dump_wait(&ofm_backend_ucx2, &ucx2usb_model);
	check_dump_wait(&ofm_backend_ff802usb, &ff802usb_model);
	check_dump_wait(&ofm_backend_ufx3, &ufx3usb_model);
	check_room_eq();
	ffusb_auto_verify = true;
	check_unit_connect();
	check_unit_changes();
	check_unit_autoset_gain();
	check_unit_off();
	check_unit_others();
	ffusb_auto_verify = false;

	check("UFX+ card match", ofm_card_match("Fireface UFX+ (123)", ufxplususb_model.card), 1);
	check("UFX II is not UFX+", ofm_card_match("Fireface UFX II", ufxplususb_model.card), 0);
	check("UFX III is not UFX+", ofm_card_match("Fireface UFX III", ufxplususb_model.card), 0);
	check("UFX+ is not original UFX", ofm_card_match("Fireface UFX+ (123)", ufxusb_model.card),
	      0);
	unsigned int duplex = SNDRV_SEQ_PORT_CAP_READ | SNDRV_SEQ_PORT_CAP_WRITE |
			      SNDRV_SEQ_PORT_CAP_SUBS_READ | SNDRV_SEQ_PORT_CAP_SUBS_WRITE;
	unsigned int caps[] = { 1u << 9, duplex, duplex, duplex };
	check("UFX+ last port", ffusb_select_control_port(-1, caps, 4), 3);
	check("fixed port ignores UMP", ffusb_select_control_port(1, caps, 4), 2);
	check("UFX+ incomplete ports", ffusb_select_control_port(-1, caps, 3), -1);
	caps[3] = SNDRV_SEQ_PORT_CAP_READ;
	check("UFX+ refuses an unusable last port", ffusb_select_control_port(-1, caps, 4), -1);
	check("UFX+ input unity", ffusb_mix_cmd(&ufxplususb_model, 0, 0, 1.0f), 0x40000000);
	check("UFX+ right input unity", ffusb_mix_cmd(&ufxplususb_model, 1, 0, 1.0f),
	      0x40008000);
	check("UFX+ playback", ffusb_mix_cmd(&ufxplususb_model, 0, 94, 1.0f), 0x57800000);
	check("UFX+ mixer mute", ffusb_mix_cmd(&ufxplususb_model, 0, 0, 0.0f), 0x40003448);
	check("UFX+ last output volume", ffusb_vol_cmd(&ufxplususb_model, 93, -650),
	      0x2310fd76);

	check("UFX input mixer", ffusb_mix_cmd(&ufxusb_model, 0, 0, 1.0f),
	      ff802_mixer_cmd(0, 0, ff802usb_encode_gain(1.0f)));
	check("UFX output volume address", ffusb_vol_cmd(&ufxusb_model, 0, -650),
	      0x1e00fd76);
	check("UFX II input mixer unity", ffusb_mix_cmd(&ufx2usb_model, 0, 0, 1.0f),
	      0x40004000);
	check("UFX II playback mixer", ffusb_mix_cmd(&ufx2usb_model, 0, 30, 1.0f),
	      0x47804000);
	check("UFX II output volume address", ffusb_vol_cmd(&ufx2usb_model, 29, -650),
	      0x0b10fd76);
	check("UFX III input mixer unity", ffusb_mix_cmd(&ufx3usb_model, 0, 0, 1.0f),
	      0x40004000);
	check("UFX III right mixer channel", ffusb_mix_cmd(&ufx3usb_model, 1, 0, 1.0f),
	      0x4000c000);
	check("UFX III playback mixer", ffusb_mix_cmd(&ufx3usb_model, 0, 94, 1.0f),
	      0x57804000);
	check("UFX III mixer minimum gain", ffusb_mix_cmd(&ufx3usb_model, 0, 0, 0.0f),
	      0x40007d76);
	check("UFX III output volume address", ffusb_vol_cmd(&ufx3usb_model, 93, -650),
	      0x2310fd76);

	/* oscmix's protocol notes: mute output 3 (register 0x0582 = 1), no parity bit */
	static const uint8_t mute[] = { 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x00,
					0x01, 0x00, 0x08, 0x2c, 0x00, 0xf7 };
	ff802usb_reg_msg(0x05820001, msg);
	check_bytes("mute msg", msg, mute, sizeof(mute));
	/* a packet captured from an 802: register 0x3f00 = 0x0900, with the parity bit */
	static const uint8_t serial[] = { 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x00,
					  0x00, 0x12, 0x00, 0x78, 0x0b, 0xf7 };
	ff802usb_reg_msg(0x3f000900, msg);
	check_bytes("serial msg", msg, serial, sizeof(serial));
	/* the UCX II's input 1 mute off is register 0 = 0. The GUI sends it as 0x80000000 (with its
	 * parity bit) because a 0 word is an empty slot; on the wire it is the same message */
	static const uint8_t in1_mute[] = { 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x00,
					    0x00, 0x00, 0x00, 0x00, 0x08, 0xf7 };
	ff802usb_reg_msg(0x80000000, msg);
	check_bytes("input 1 mute msg", msg, in1_mute, sizeof(in1_mute));
	ff802usb_reg_msg(0, msg);
	check_bytes("register 0 = 0 msg", msg, in1_mute, sizeof(in1_mute));
	check("parity of 0", ff802_parity(0), 0x80000000);
	check("parity is idempotent", ff802_parity(0x80c00000), 0x80c00000);

	check("gain off", ff802usb_encode_gain(0.0f), 0);
	check("gain unity", ff802usb_encode_gain(1.0f), 0x9000);
	check("gain +6 dB", ff802usb_encode_gain(2.0f), 0xa000);
	check("gain clamp", ff802usb_encode_gain(8.0f), 0xa000);
	/* 0x4000 would be -0.5: the fine steps end just below */
	check("gain -6 dB", ff802usb_encode_gain(0.5f), 0x8800);
	check("gain that rounds to -6 dB", ff802usb_encode_gain(0.49999f), 0x8800);
	check("gain below -6 dB", ff802usb_encode_gain(0.4999f), 0x3ffd);
	check("inverted unity", ff802usb_encode_gain(-1.0f), 0xf000);
	check("inverted +6 dB", ff802usb_encode_gain(-2.0f), 0xe000);
	check("inverted -6 dB", ff802usb_encode_gain(-0.5f), 0xf800);
	check("inverted -40 dB", ff802usb_encode_gain(-0.01f), 0x8000 - 328);
	check("gain not a number", ff802usb_encode_gain(NAN), 0);

	/* no faster than the unit's DSP works, whatever the MIDI buffer takes */
	check("a tick", ffusb_paced_room(3968, 20000), 160 * FF802USB_MSG_LEN);
	check("a long wait", ffusb_paced_room(3968, 2000000), 160 * FF802USB_MSG_LEN);
	check("a tick that comes early", ffusb_paced_room(3968, 5000), 40 * FF802USB_MSG_LEN);
	check("no time gone by", ffusb_paced_room(3968, 0), 0);
	check("a nearly full buffer", ffusb_paced_room(100, 20000), 100);
	check("a full buffer", ffusb_paced_room(-28, 20000), -28);
	check("gain -40 dB", ff802usb_encode_gain(0.01f), 328);

	check("rate 48k", ff802usb_rate(2), 48000);
	check("rate 192k", ff802usb_rate(8), 192000);
	check("rate bad", ff802usb_rate(9), 0);

	/* register notifications: clock source and rate */
	struct ff802usb_info info = { .m = &ff802usb_model, .clock = -1, .rate = -1 };
	static struct ofm_shm s;
	uint8_t pkt[7 + 5 * 3 * 30];
	memcpy(pkt, (uint8_t[]){ 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x00 }, 6);
	put_word(pkt + 6, 0x3d200003);
	put_word(pkt + 11, 0x3d210005);
	pkt[16] = 0xf7;
	/* link health: no reply until the unit sends something, however long that takes */
	check("link: opened", ffusb_link_state(&info, 0), DFU_STATE_NO_REPLY);
	check("link: never answered", ffusb_link_state(&info, 10 * FFUSB_REPLY_TIMEOUT_MS),
	      DFU_STATE_NO_REPLY);
	pkt[3] = 0x0e;   /* not RME's header: not a reply */
	check("foreign sysex", ff802usb_handle_sysex(pkt, 17, &info, &s), -1);
	check("foreign sysex is no reply", info.replies, 0);
	pkt[3] = 0x0d;
	check("subid", ff802usb_handle_sysex(pkt, 17, &info, &s), 0);
	check("clock", info.clock, 3);
	check("rate", info.rate, 5);
	check("replies", info.replies, 1);
	check("link: answered", ffusb_link_state(&info, 0), DFU_STATE_ACTIVE);
	/* it has sent no levels yet, so silence says nothing: no reopen and resend */
	check("link: no levels, silent", ffusb_link_state(&info, FFUSB_REPLY_TIMEOUT_MS),
	      DFU_STATE_ACTIVE);

	/* levels: subid 4 (inputs), channel 3 at half scale; delivered in two pieces */
	memset(pkt, 0, sizeof(pkt));
	memcpy(pkt, (uint8_t[]){ 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x04 }, 6);
	put_word(pkt + 6 + 5 * (3 * 2 + 2), (1u << 22) << 4);   /* peak word of channel 3 */
	put_word(pkt + 6 + 5 * (3 * 2 + 1), 1u << 19);   /* its RMS, high word: 0.25^2 * 2^55 */
	put_word(pkt + 6 + 5 * (3 * 3), 0x80000000u);     /* channel 4: low word only */
	pkt[sizeof(pkt) - 1] = 0xf7;
	struct ff802usb_rx rx = { 0 };
	ff802usb_rx_feed(&rx, pkt, 100, &info, &s);
	ff802usb_rx_feed(&rx, pkt + 100, sizeof(pkt) - 100, &info, &s);
	check("level packets", info.level_packets, 1);
	check("level packets are replies", info.replies, 2);
	/* once levels have come, they come all the time: 3 s without any is a dead link */
	check("link: levels", ffusb_link_state(&info, FFUSB_REPLY_TIMEOUT_MS - 1), DFU_STATE_ACTIVE);
	check("link: levels stopped", ffusb_link_state(&info, FFUSB_REPLY_TIMEOUT_MS), -ENODATA);
	if (fabsf(s.peak_src[2] - 0.5f) > 1e-6f || s.peak_src[1] != 0.0f) {
		fprintf(stderr, "input meters: %g %g\n", s.peak_src[1], s.peak_src[2]);
		failed = 1;
	}
	if (fabsf(s.rms_src[2] - 0.25f) > 1e-6f || fabsf(s.rms_src[3] - 0x1p-12f) > 1e-9f ||
	    s.rms_src[1] != 0.0f || s.over_src[2] != 0.0f) {
		fprintf(stderr, "input RMS: %g %g %g\n", s.rms_src[1], s.rms_src[2], s.rms_src[3]);
		failed = 1;
	}

	/* output volume: the 802's channel commands; the UCX II's 0x0500 + 0x40 * output */
	check("802 vol", ffusb_vol_cmd(&ff802usb_model, 0, -60), 0x1e00ffc4);
	check("802 vol out 3", ffusb_vol_cmd(&ff802usb_model, 2, 0), 0x20000000);
	check("UCX II vol out 3", ffusb_vol_cmd(&ucx2usb_model, 2, -650), 0x0580fd76);

	/* UCX II: clock registers 0x3064/0x3065, 20 inputs */
	info = (struct ff802usb_info){ .m = &ucx2usb_model, .clock = -1, .rate = -1 };
	memset(&s, 0, sizeof(s));
	memset(pkt, 0, sizeof(pkt));
	memcpy(pkt, (uint8_t[]){ 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x00 }, 6);
	put_word(pkt + 6, 0x30640004);
	put_word(pkt + 11, 0x30650001);
	pkt[16] = 0xf7;
	ff802usb_handle_sysex(pkt, 17, &info, &s);
	check("UCX II clock", info.clock, 4);
	check("UCX II rate", info.rate, 1);
	memset(pkt, 0, sizeof(pkt));
	memcpy(pkt, (uint8_t[]){ 0xf0, 0x00, 0x20, 0x0d, 0x10, 0x04 }, 6);
	put_word(pkt + 6 + 5 * (3 * 25 + 2), (1u << 22) << 4);  /* past the UCX II's inputs */
	pkt[sizeof(pkt) - 1] = 0xf7;
	ff802usb_handle_sysex(pkt, sizeof(pkt), &info, &s);
	check("UCX II ignores channel 26", s.peak_src[25] != 0.0f, 0);

	/* the rawmidi proc file */
	const char *proc =
		"Fireface 802 (23735948)\n\n"
		"Output 0\n  Tx bytes     : 0\n"
		"Output 1\n  Tx bytes     : 120\n  Owner PID    : 1234\n  Mode         : native\n"
		"  Buffer size  : 4096\n  Avail        : 4000\n"
		"Input 0\n  Rx bytes     : 0\n";
	check("avail 1", ff802usb_proc_avail(proc, 1), 4000);
	check("avail 0 (closed)", ff802usb_proc_avail(proc, 0), -1);
	check("avail 2 (none)", ff802usb_proc_avail(proc, 2), -1);

	if (!failed)
		printf("test_fireface_usb: ok\n");
	return failed;
}
