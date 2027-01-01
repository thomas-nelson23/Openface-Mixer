/*
 * Original Babyface in proprietary mode. Protocol reference:
 * TotalControl, docs/spec/BABYFACE-CLASSIC-PROTOCOL-SPEC.md, sections 4, 5, 10, 11.
 * Without a PCM driver we need only interface 1 (meters) and device-recipient
 * control transfers. Never detach a driver or change the streaming interfaces.
 */
#include <errno.h>
#include <libusb.h>
#include <math.h>
#include <stdlib.h>
#include <unistd.h>

#include "backend.h"
#include "babyface_hwdep.h"
#include "babyface_meters.h"
#include "digiface_usb.h"

#define INPUTS 10
#define OUTPUTS 12
#define SOURCES (INPUTS + OUTPUTS)
#define MIXER_IFACE 1
#define TIMEOUT_MS 200

struct babyface {
	libusb_context *ctx;
	libusb_device_handle *usb;
	int fd;                    /* optional snd-fireface-uc hwdep */
	char node[160];
	int routes;
	uint32_t sent[OUTPUTS][SOURCES], master[OUTPUTS];
	uint32_t preamps;
};

static void *create(void)
{
	struct babyface *b = calloc(1, sizeof(*b));
	if (b)
		b->fd = -1;
	return b;
}

static bool is_open(void *h)
{
	struct babyface *b = h;
	return b->fd >= 0 || b->usb;
}

static const char *out_node(void *h)
{
	struct babyface *b = h;
	return b->node[0] ? b->node : NULL;
}

static void disconnect(void *h)
{
	struct babyface *b = h;
	if (b->fd >= 0) {
		close(b->fd);
		b->fd = -1;
	}
	b->node[0] = 0;
	if (b->usb) {
		libusb_release_interface(b->usb, MIXER_IFACE);
		libusb_close(b->usb);
		b->usb = NULL;
	}
}

static void destroy(void *h)
{
	struct babyface *b = h;
	disconnect(b);
	if (b->ctx)
		libusb_exit(b->ctx);
	free(b);
}

static int connect_device(void *h)
{
	struct babyface *b = h;
	if (is_open(b))
		return DFU_STATE_ACTIVE;
	int fd = bf_hwdep_open();
	if (fd >= 0) {
		b->fd = fd;
		if (bf_hwdep_node(fd, b->node, sizeof(b->node)) < 0)
			b->node[0] = 0;
		return DFU_STATE_ACTIVE;
	}
	if (fd != -ENODEV) {
		if (fd == -EPROTO)
			return DFU_STATE_WRONG_DRIVER;
		if (fd == -EACCES || fd == -EPERM)
			return DFU_STATE_NO_ACCESS;
		return fd == -EBUSY ? DFU_STATE_BUSY : DFU_STATE_ERROR;
	}
	if (!b->ctx && libusb_init(&b->ctx) < 0)
		return DFU_STATE_ERROR;
	libusb_device **list;
	ssize_t n = libusb_get_device_list(b->ctx, &list);
	if (n < 0)
		return DFU_STATE_ERROR;
	int state = DFU_STATE_NO_DEVICE;
	for (ssize_t i = 0; i < n; i++) {
		struct libusb_device_descriptor desc;
		if (libusb_get_device_descriptor(list[i], &desc) ||
		    !bf_usb_id(desc.idVendor, desc.idProduct))
			continue;
		libusb_device_handle *usb;
		int err = libusb_open(list[i], &usb);
		if (!err) {
			err = libusb_claim_interface(usb, MIXER_IFACE);
			if (!err) {
				b->usb = usb;
				state = DFU_STATE_ACTIVE;
				break;
			}
			libusb_close(usb);
		}
		state = err == LIBUSB_ERROR_ACCESS ? DFU_STATE_NO_ACCESS :
			err == LIBUSB_ERROR_BUSY ? DFU_STATE_BUSY : DFU_STATE_ERROR;
		break;
	}
	libusb_free_device_list(list, 1);
	return state;
}

static int usb_rate(struct babyface *b)
{
	/* Status register 0x11, bits 24..27: speed band and base rate. */
	static const int rates[] = { 32000, 44100, 48000, 48000, 64000, 88200,
				     96000, 96000, 128000, 176400, 192000, 192000 };
	unsigned char data[4];
	int n = libusb_control_transfer(b->usb, 0xc0, 0x11, 0, 0, data, sizeof(data), TIMEOUT_MS);
	if (n != sizeof(data))
		return -EIO;
	unsigned int i = data[3] & 15;
	return i < sizeof(rates) / sizeof(rates[0]) ? rates[i] : 0;
}

static int status(void *h, struct ofm_shm *s, bool *reset)
{
	struct babyface *b = h;
	int rate = b->fd >= 0 ? bf_hwdep_rate(b->fd) : usb_rate(b);
	if (rate < 0)
		return rate;
	*reset = false;
	s->rate = rate;
	s->dev_status = out_node(b) != NULL;
	return 0;
}

static int write_control(struct babyface *b, uint8_t req, uint16_t value, uint16_t index)
{
	if (b->fd >= 0)
		return bf_hwdep_write(b->fd, req, value, index);
	return libusb_control_transfer(b->usb, 0x40, req, value, index, NULL, 0, TIMEOUT_MS);
}

/* 18-bit linear levels. The low two bits share wIndex with the address. */
static int put(struct babyface *b, uint16_t address, float gain, uint32_t *sent, bool full)
{
	uint32_t level = gain > 0 ? lroundf(fminf(gain, 2) * 32768) : 0;
	if (!full && *sent == level)
		return 0;
	int r = write_control(b, 0x12, level >> 2, address | ((level & 3) << 14));
	if (r < 0)
		return r;
	*sent = level;
	return 0;
}

/* dev_config bytes: AN1 and AN2 gain index + 1 (0 leaves it alone),
 * switch values, switch mask. Only phantom 1/2 and instrument 2 exist.
 * Never reassert an unrelated switch when changing another one. */
static int preamps(struct babyface *b, uint32_t config, bool full)
{
	uint32_t last = full ? 0 : b->preamps;
	uint8_t values = config >> 16, mask = config >> 24;
	if ((config & 255) > 19 || ((config >> 8) & 255) > 19 ||
	    (mask & ~0x23) || (values & ~mask))
		config = values = mask = 0;
	for (int c = 0; c < 2; c++) {
		uint8_t gain = config >> (8*c);
		if (gain && gain != (uint8_t)(last >> (8*c))) {
			int r = write_control(b, 0x1a, gain - 1, c);
			if (r < 0)
				return r;
		}
	}
	uint8_t changed = mask & (~(last >> 24) | (values ^ (last >> 16)));
	/* The original model uses one masked transfer per switch. */
	for (unsigned bit = 1; bit <= changed; bit <<= 1) {
		if (!(changed & bit))
			continue;
		int r = write_control(b, 0x17, values & bit, bit);
		if (r < 0)
			return r;
	}
	b->preamps = config;
	return 0;
}

static int sync_mix(void *h, struct ofm_shm *s, bool full)
{
	struct babyface *b = h;
	b->routes = 0;
	/* On reconnect the old levels are unknown. Silence every output before
	 * replacing routes and restore masters only after the whole mix succeeds. */
	if (full) {
		for (int o = 0; o < OUTPUTS; o++) {
			int r = put(b, 0x3e0 + o, 0, &b->master[o], true);
			if (r < 0)
				return r;
		}
	}
	for (int o = 0; o < OUTPUTS; o++) {
		for (int i = 0; i < SOURCES; i++) {
			/* Two reserved FX slots at the end of each 24-source row. */
			int k = i < INPUTS ? i : OFM_N_IN + i - INPUTS;
			int r = put(b, 24*o + i, s->gain[o][k], &b->sent[o][i], full);
			if (r < 0)
				return r;
			b->routes += b->sent[o][i] != 0;
		}
	}
	int r = preamps(b, s->dev_config, full);
	if (r < 0)
		return r;
	for (int o = 0; o < OUTPUTS; o++) {
		r = put(b, 0x3e0 + o, s->out_gain[o], &b->master[o], false);
		if (r < 0)
			return r;
	}
	return 0;
}

static int routes(void *h) { return ((struct babyface *)h)->routes; }

static int meters(void *h, struct ofm_shm *s)
{
	struct babyface *b = h;
	int r;
	if (b->fd >= 0) {
		r = bf_hwdep_meters(b->fd, s);
	} else {
		unsigned char packet[512];
		int n;
		int err = libusb_bulk_transfer(b->usb, 0x85, packet, sizeof(packet), &n, 8);
		r = !err ? babyface_meters(s, packet, n, INPUTS) :
			err == LIBUSB_ERROR_TIMEOUT ? -ETIMEDOUT : -EIO;
	}
	s->dev_status2 = r == -EAGAIN ? 0 : -r;
	return r;
}

const struct ofm_backend ofm_backend_babyface = {
	.key = "babyface", .name = "Babyface", .out_node = out_node,
	.create = create, .destroy = destroy, .open = connect_device,
	.close = disconnect, .is_open = is_open, .status = status, .sync = sync_mix,
	.routes = routes, .meters = meters, .meter_us = 10000, .meter_idle_us = 500000,
};
