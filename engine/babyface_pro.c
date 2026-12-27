/* Babyface Pro / Pro FS: ALSA controls from snd-usb-audio (CC) or
 * snd-usb-babyface-pro. */
#include <endian.h>
#include <errno.h>
#include <linux/usbdevice_fs.h>
#include <fcntl.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <sound/asound.h>

#include "backend.h"
#include "digiface_usb.h"

enum model { PRO_CC, PRO_NATIVE };

struct control {
	unsigned int numid;
	int last[2];
};

struct babyface {
	enum model model;
	int fd, meter_fd, card, routes;
	bool subscribed;
	uint16_t serial;
	char name[64];
	struct control send[12][24], master[12];
};

static void *create(void)
{
	struct babyface *b = calloc(1, sizeof(*b));
	if (b)
		b->fd = b->meter_fd = -1;
	return b;
}

static bool is_open(void *h) { return ((struct babyface *)h)->fd >= 0; }
static int routes(void *h) { return ((struct babyface *)h)->routes; }
static const char *card_name(void *h) { return is_open(h) ? ((struct babyface *)h)->name : NULL; }

static void disconnect(void *h)
{
	struct babyface *b = h;
	if (b->meter_fd >= 0)
		close(b->meter_fd);
	b->meter_fd = -1;
	if (b->fd >= 0)
		close(b->fd);
	b->fd = -1;
}

static void destroy(void *h)
{
	disconnect(h);
	free(h);
}

static bool lookup(int fd, struct control *ctl, const char *name, int index, int count, int max)
{
	struct snd_ctl_elem_info info = {0};
	info.id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
	info.id.index = index;
	snprintf((char *)info.id.name, sizeof(info.id.name), "%s", name);
	if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &info) < 0 ||
	    info.type != SNDRV_CTL_ELEM_TYPE_INTEGER || info.count != (unsigned)count ||
	    info.value.integer.min != 0 || info.value.integer.max != max ||
	    !(info.access & SNDRV_CTL_ELEM_ACCESS_WRITE))
		return false;
	ctl->numid = info.id.numid;
	return true;
}

/* Validate the entire layout before allowing any writes. */
static bool controls(struct babyface *b)
{
	static const char *const out[] = { "AN1", "AN2", "PH3", "PH4", "AS1", "AS2",
		"ADAT3", "ADAT4", "ADAT5", "ADAT6", "ADAT7", "ADAT8" };
	static const char *const in[] = { "AN1", "AN2", "IN3", "IN4" };
	static const char *const pair[] = { "AN1/2", "PH3/4", "AS1/2", "ADAT3/4",
		"ADAT5/6", "ADAT7/8" };
	static const char *const src[] = { "AN1", "AN2", "AN3", "AN4", "AS1/2",
		"ADAT3/4", "ADAT5/6", "ADAT7/8", "PB1", "PB2", "PB3", "PB4", "PB5", "PB6" };
	char name[64];
	if (b->model == PRO_NATIVE) {
		for (int p = 0; p < 6; p++) {
			snprintf(name, sizeof(name), "%s Playback Volume", pair[p]);
			if (!lookup(b->fd, &b->master[p], name, p, 2, 193))
				return false;
			for (int i = 0; i < 14; i++) {
				snprintf(name, sizeof(name), "%s Playback Volume", src[i]);
				if (!lookup(b->fd, &b->send[p][i], name, p*14+i, 2,
					    i < 4 ? 0x2d41 : 0x4000))
					return false;
			}
		}
		return true;
	}
	for (int o = 0; o < 12; o++) {
		snprintf(name, sizeof(name), "Main-Out %s", out[o]);
		if (!lookup(b->fd, &b->master[o], name, 0, 1, 65536))
			return false;
		for (int i = 0; i < 24; i++) {
			snprintf(name, sizeof(name), "%s-%s-%s Playback Volume",
				 i < 2 ? "Mic" : i < 12 ? "Line" : "PCM",
				 i < 4 ? in[i] : out[i % 12], out[o]);
			if (!lookup(b->fd, &b->send[o][i], name, 0, 1, 65536))
				return false;
		}
	}
	return true;
}

static int connect_card(void *h)
{
	struct babyface *b = h;
	int state = DFU_STATE_NO_DEVICE;
	FILE *cards = fopen("/proc/asound/cards", "r");
	if (!cards)
		return state;
	char line[256];
	int n;
	while (fgets(line, sizeof(line), cards)) {
		if (sscanf(line, "%d", &n) != 1)
			continue;
		bool native = strstr(line, "]: BabyfacePro -") != NULL;
		char path[80];
		if (!native) {
			snprintf(path, sizeof(path), "/proc/asound/card%d/usbid", n);
			FILE *f = fopen(path, "r");
			if (!f)
				continue;
			unsigned vendor, product;
			int ok = fscanf(f, "%x:%x", &vendor, &product);
			fclose(f);
			if (ok != 2 || vendor != 0x2a39 || product != 0x3fb0)
				continue;
		}
		snprintf(path, sizeof(path), "/dev/snd/controlC%d", n);
		int fd = open(path, O_RDWR | O_CLOEXEC | O_NONBLOCK);
		if (fd < 0) {
			if (errno == EACCES)
				state = DFU_STATE_NO_ACCESS;
			continue;
		}
		struct snd_ctl_card_info info = {0};
		if (ioctl(fd, SNDRV_CTL_IOCTL_CARD_INFO, &info) < 0 ||
		    (native && strcmp((char *)info.driver, "BabyfacePro"))) {
			close(fd);
			continue;
		}
		b->model = native ? PRO_NATIVE : PRO_CC;
		b->fd = fd;
		b->card = n;
		snprintf(b->name, sizeof(b->name), "%s", info.name);
		if (controls(b)) {
			int enable = 1;
			b->subscribed = native &&
				ioctl(fd, SNDRV_CTL_IOCTL_SUBSCRIBE_EVENTS, &enable) == 0;
			state = DFU_STATE_ACTIVE;
			break;
		}
		disconnect(b);
		state = DFU_STATE_WRONG_DRIVER;
	}
	fclose(cards);
	return state;
}

/* Dedicated meter interface in proprietary mode. Resolve it from this ALSA
 * card, never just the first matching USB device. USBDEVFS_CLAIMINTERFACE
 * fails if busy and does not detach a kernel driver. */
static int usb_number(int card, const char *name)
{
	char path[128];
	snprintf(path, sizeof(path), "/sys/class/sound/card%d/device/../%s", card, name);
	FILE *f = fopen(path, "r");
	if (!f)
		return -1;
	int n;
	int ok = fscanf(f, "%d", &n);
	fclose(f);
	return ok == 1 ? n : -1;
}

static int open_meters(int card)
{
	int bus = usb_number(card, "busnum"), device = usb_number(card, "devnum");
	if (bus < 1 || device < 1)
		return -ENODEV;
	char path[64];
	snprintf(path, sizeof(path), "/dev/bus/usb/%03d/%03d", bus, device);
	int fd = open(path, O_RDWR | O_CLOEXEC);
	if (fd < 0)
		return -errno;
	unsigned int interface = 1;
	if (ioctl(fd, USBDEVFS_CLAIMINTERFACE, &interface) < 0) {
		int error = errno;
		close(fd);
		return -error;
	}
	return fd;
}

/* Packet layout documented by Ismaïl Bahloul in TuxMix, babyface_meters.rs.
 * 40 little-endian powers followed by 40 peaks. Skip playback padding
 * (24-25) and the FX return (38-39). The device holds peaks between reads. */
static int decode_meters(struct ofm_shm *s, const unsigned char *data, int bytes)
{
	if (bytes != 480)
		return -EMSGSIZE;
	for (int slot = 0; slot < 38; slot++) {
		if (slot == 24 || slot == 25)
			continue;
		uint64_t power;
		uint32_t peak;
		memcpy(&power, data + 8 * slot, sizeof(power));
		memcpy(&peak, data + 320 + 4 * slot, sizeof(peak));
		float p = (le32toh(peak) & ~15u) / 0x1p27f;
		float rms = sqrt(le64toh(power) / 0x1p55);
		if (slot < 24) {
			int k = slot < 12 ? slot : OFM_N_IN + slot - 12;
			raise_peak(&s->peak_src[k], p);
			raise_peak(&s->rms_src[k], rms);
		} else {
			raise_peak(&s->peak_out[slot - 26], p);
			raise_peak(&s->rms_out[slot - 26], rms);
		}
	}
	return 0;
}

static int meters(void *h, struct ofm_shm *s)
{
	struct babyface *b = h;
	if (b->meter_fd < 0)
		return -ENODEV;
	unsigned char packet[512];
	struct usbdevfs_bulktransfer readout = {
		.ep = 0x85, .len = sizeof(packet), .timeout = 8, .data = packet,
	};
	int n = ioctl(b->meter_fd, USBDEVFS_BULK, &readout);
	int result = n < 0 ? -errno : decode_meters(s, packet, n);
	if (result < 0) {
		close(b->meter_fd);
		b->meter_fd = -1;
		s->dev_status2 = -result;
	}
	return result;
}

static int status(void *h, struct ofm_shm *s, bool *reset)
{
	struct babyface *b = h;
	struct snd_ctl_card_info info;
	if (ioctl(b->fd, SNDRV_CTL_IOCTL_CARD_INFO, &info) < 0)
		return -errno;
	*reset = false;
	/* Retry on the slower status timer. Meter failures never reset the mix. */
	if (b->model == PRO_NATIVE && b->meter_fd < 0)
		b->meter_fd = open_meters(b->card);
	s->dev_status2 = b->model != PRO_NATIVE ? ENOTSUP :
			 b->meter_fd < 0 ? -b->meter_fd : 0;
	for (const char *dir = "pc"; *dir; dir++) {
		char path[96], line[128];
		snprintf(path, sizeof(path), "/proc/asound/card%d/pcm0%c/sub0/hw_params", b->card, *dir);
		FILE *f = fopen(path, "r");
		if (!f)
			continue;
		unsigned rate = 0;
		while (fgets(line, sizeof(line), f) && sscanf(line, "rate: %u", &rate) != 1)
			;
		fclose(f);
		if (rate) {
			s->rate = rate;
			break;
		}
	}
	return 0;
}

static int put(int fd, struct control *ctl, int l, int r, bool full)
{
	if (!full && l == ctl->last[0] && r == ctl->last[1])
		return 0;
	struct snd_ctl_elem_value v = {0};
	v.id.numid = ctl->numid;
	v.value.integer.value[0] = l;
	v.value.integer.value[1] = r;
	if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_WRITE, &v) < 0)
		return -errno;
	ctl->last[0] = l;
	ctl->last[1] = r;
	return 0;
}

static int level(float gain, int max)
{
	/* The shared matrix already includes the mono centre pan attenuation. */
	int unity = max == 65536 ? 32768 : 8192;
	return gain > 0 ? lroundf(fminf(gain * unity, max)) : 0;
}

static int master(float gain)
{
	/* Native masters use half-dB steps, with 0 reserved for mute. */
	return gain > 0 ? lroundf(fminf(193, fmaxf(0, 181 + 40 * log10f(gain)))) : 0;
}

/* The native driver applies OUT and MIX turns itself. Read its final
 * control values, never replay wheel deltas (acceleration and the selected
 * channels belong to the driver). ALSA also notifies us of our own writes. */
static void panel_event(struct babyface *b, struct ofm_shm *s, unsigned int id)
{
	for (int p = 0; p < 3; p++) {
		for (int k = 0; k < 6; k++) {
			struct control *ctl = k ? &b->send[p][k-1] : &b->master[p];
			if (id != ctl->numid)
				continue;
			struct snd_ctl_elem_value v = {0};
			v.id.numid = id;
			if (ioctl(b->fd, SNDRV_CTL_IOCTL_ELEM_READ, &v) < 0)
				return;
			long raw = v.value.integer.value[0];
			/* A balance edit has no single corresponding fader. */
			if (raw != v.value.integer.value[1] ||
			    (!s->panel[p][k] && raw == ctl->last[0] && raw == ctl->last[1])) {
				s->panel[p][k] = 0;
				return;
			}
			uint32_t word;
			do {
				if (++b->serial == 0)
					b->serial = 1;
				word = ((uint32_t)b->serial << 16) | (uint16_t)raw;
			} while (word == s->panel_ack[p][k]);
			s->panel[p][k] = word;
			return;
		}
	}
}

static void panel_events(struct babyface *b, struct ofm_shm *s)
{
	struct snd_ctl_event events[32];
	/* One bounded, nonblocking read per tick, including after a full restore. */
	ssize_t bytes = read(b->fd, events, sizeof(events));
	for (int i = 0; i < bytes / (ssize_t)sizeof(events[0]); i++) {
		struct snd_ctl_event *ev = &events[i];
		if (ev->type == SNDRV_CTL_EVENT_ELEM && ev->data.elem.mask == SNDRV_CTL_EVENT_MASK_VALUE)
			panel_event(b, s, ev->data.elem.id.numid);
	}
}

/* Leave the wheel alone until the GUI has consumed its change. On
 * acknowledgement, compare against the physical level so adopting it
 * costs no USB write, but a muted or otherwise protected route stays off. */
static int panel_put(struct babyface *b, struct ofm_shm *s, int p, int k,
		     struct control *ctl, int l, int r, bool full)
{
	if (p < 3 && k < 6) {
		uint32_t pending = s->panel[p][k];
		if (pending && !full) {
			if (s->panel_ack[p][k] != pending)
				return 0;
			ctl->last[0] = ctl->last[1] = (uint16_t)pending;
			s->panel[p][k] = 0;
		}
	}
	return put(b->fd, ctl, l, r, full);
}

static int sync_mix(void *h, struct ofm_shm *s, bool full)
{
	struct babyface *b = h;
	int r;
	b->routes = 0;
	s->dev_status = 0;
	if (full)
		memset(s->panel, 0, sizeof(s->panel));
	if (b->model == PRO_NATIVE) {
		for (int p = 0; p < 6; p++) {
			int o = 2*p;
			for (int i = 0; i < 14; i++) {
				/* Analog inputs pan independently. Digital and playback
				 * controls address only L->L and R->R of a stereo pair. */
				int k = i < 4 ? i : i < 8 ? 4 + 2*(i-4) : OFM_N_IN + 2*(i-8);
				/* Flag sends the native control cannot represent. */
				if (i >= 4 && (s->gain[o][k+1] || s->gain[o+1][k]))
					s->dev_status = 1;
				int max = i < 4 ? 0x2d41 : 0x4000;
				int l = level(s->gain[o][k], max);
				int right = level(s->gain[o+1][k + (i >= 4)], max);
				b->routes += (l != 0) + (right != 0);
				if ((r = panel_put(b, s, p, i+1, &b->send[p][i], l, right, full)) < 0)
					return r;
			}
			if ((r = panel_put(b, s, p, 0, &b->master[p], master(s->out_gain[o]),
					   master(s->out_gain[o+1]), full)) < 0)
				return r;
		}
		if (b->subscribed)
			panel_events(b, s);
		return 0;
	}
	for (int o = 0; o < 12; o++) {
		for (int i = 0; i < 24; i++) {
			int k = i < 12 ? i : OFM_N_IN + i - 12;
			int v = level(s->gain[o][k], 65536);
			b->routes += v != 0;
			if ((r = put(b->fd, &b->send[o][i], v, 0, full)) < 0)
				return r;
		}
		if ((r = put(b->fd, &b->master[o], level(s->out_gain[o], 65536), 0, full)) < 0)
			return r;
	}
	return 0;
}

const struct ofm_backend ofm_backend_babyfacepro = {
	.key = "babyfacepro", .name = "Babyface Pro / Pro FS",
	.out_node_card = "Babyface Pro", .out_node = card_name,
	.create = create, .destroy = destroy, .open = connect_card,
	.close = disconnect, .is_open = is_open, .status = status, .sync = sync_mix,
	.routes = routes, .meters = meters, .meter_us = 10000, .meter_idle_us = 500000,
};
