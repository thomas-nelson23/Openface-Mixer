/* Capture original Babyface vendor requests without opening any USB device. */
#include <assert.h>
#include <libusb.h>
#include <stdio.h>
#include <string.h>

static int writes, fail_at, rate_index, meter_size = 456;
static struct {
	uint8_t request;
	uint16_t value, index;
} logbook[640];

static int fake_control(libusb_device_handle *usb, uint8_t type, uint8_t req, uint16_t val,
			uint16_t idx, unsigned char *data, uint16_t len, unsigned timeout)
{
	if (type == 0xc0) {
		assert(req == 0x11 && !val && !idx && len == 4);
		data[3] = rate_index;
		return rate_index < 0 ? 3 : 4;
	}
	assert(type == 0x40 && !len && !data);
	assert(writes < 640);
	logbook[writes].request = req;
	logbook[writes].value = val;
	logbook[writes].index = idx;
	return ++writes == fail_at ? LIBUSB_ERROR_IO : 0;
}

static int fake_bulk(libusb_device_handle *usb, unsigned char ep, unsigned char *data,
		     int len, int *done, unsigned timeout)
{
	assert(ep == 0x85 && len == 512 && timeout);
	if (meter_size < 0)
		return LIBUSB_ERROR_TIMEOUT;
	memset(data, 0, len);
	*done = meter_size;
	/* Last input, first and last playback channels, first and last outputs. */
	for (int i = 9; i < 38; i++) {
		data[8*i + 6] = 0x20;
		data[304 + 4*i + 3] = i == 9 ? 2 : i == 10 ? 8 : 4;
	}
	data[0] = data[304] = 31;  /* below range */
	return 0;
}

#define libusb_control_transfer fake_control
#define libusb_bulk_transfer fake_bulk
#include "../engine/babyface.c"
#undef libusb_control_transfer
#undef libusb_bulk_transfer

static void check_reads(void)
{
	struct babyface b = { .fd = -1 };
	struct ofm_shm s = {0};
	bool reset = true;
	rate_index = 1;
	assert(!status(&b, &s, &reset) && s.rate == 44100 && !reset && !s.dev_status);
	rate_index = 6;
	assert(!status(&b, &s, &reset) && s.rate == 96000);
	rate_index = 10;
	assert(!status(&b, &s, &reset) && s.rate == 192000);
	rate_index = 15;
	assert(!status(&b, &s, &reset) && !s.rate);
	rate_index = -1;
	assert(status(&b, &s, &reset) < 0);

	meter_size = 480;   /* Pro packet */
	assert(meters(&b, &s) == -EMSGSIZE && !s.peak_src[9]);
	meter_size = -1;
	assert(meters(&b, &s) < 0 && s.dev_status2 == ETIMEDOUT);
	meter_size = 456;
	s.peak_out[1] = 1;
	assert(!meters(&b, &s) && !s.dev_status2);
	assert(!s.peak_src[0] && !s.rms_src[0]);
	assert(s.peak_src[9] == 0.25 && s.rms_src[9] == 0.5 && !s.peak_src[10]);
	assert(s.peak_src[OFM_N_IN] == 1 && s.peak_src[OFM_N_IN+11] == 0.5);
	assert(s.rms_src[OFM_N_IN] == 0.5 && !s.peak_src[OFM_N_IN+12]);
	assert(s.peak_out[0] == 0.5 && s.peak_out[1] == 1);
	assert(s.rms_out[11] == 0.5 && !s.rms_out[12] && !s.peak_out[13]);
}

static void check_write(int i, int request, int value, int index)
{
	assert(i < writes && logbook[i].request == request);
	assert(logbook[i].value == value && logbook[i].index == index);
}

static void check_mix(void)
{
	struct babyface b = { .fd = -1 };
	struct ofm_shm s = {0};
	s.gain[0][9] = 0.5;
	s.gain[0][10] = 1;    /* outside this device */
	s.gain[0][OFM_N_IN] = 1;
	s.gain[2][1] = 3.0f / 32768;
	s.gain[11][OFM_N_IN+11] = 3;
	s.out_gain[2] = 1;
	assert(!sync_mix(&b, &s, true) && routes(&b) == 4 && writes == 277);
	for (int o = 0; o < 12; o++) {
		check_write(o, 0x12, 0, 0x3e0 + o);
		for (int i = 0; i < 22; i++) {
			int k = 12 + o*22 + i;
			assert(logbook[k].request == 0x12);
			assert((logbook[k].index & 0x3fff) == o*24 + i);
		}
	}
	check_write(21, 0x12, 0x1000, 9);
	check_write(22, 0x12, 0x2000, 10);
	check_write(57, 0x12, 0, 0xc031);
	check_write(275, 0x12, 0x4000, 285);
	check_write(276, 0x12, 0x2000, 0x3e2);
	assert(!sync_mix(&b, &s, false) && writes == 277);
	s.gain[2][1] = -1;
	s.out_gain[2] = 0;
	assert(!sync_mix(&b, &s, false) && writes == 279 && routes(&b) == 3);
	check_write(277, 0x12, 0, 49);
	check_write(278, 0x12, 0, 0x3e2);

	/* Explicit gain 0 and 60 dB, AN1 phantom on, AN2 Hi-Z off. */
	writes = 0;
	s.dev_config = 0x21011301;
	assert(!sync_mix(&b, &s, false) && writes == 4);
	check_write(0, 0x1a, 0, 0);
	check_write(1, 0x1a, 18, 1);
	check_write(2, 0x17, 1, 1);
	check_write(3, 0x17, 0, 0x20);
	s.dev_config = 0x23211301;
	assert(!sync_mix(&b, &s, false) && writes == 6);
	check_write(4, 0x17, 0, 2);
	check_write(5, 0x17, 0x20, 0x20);
	assert(!sync_mix(&b, &s, false) && writes == 6);
	s.dev_config = 0;
	assert(!sync_mix(&b, &s, false) && writes == 6);
	s.dev_config = 0xffffffff;
	assert(!sync_mix(&b, &s, false) && writes == 6);
	s.dev_config = 0x01010000;
	assert(!sync_mix(&b, &s, false) && writes == 7);
	check_write(6, 0x17, 1, 1);

	/* Abort before preamps or unmuting on a failed restore. */
	writes = 0;
	fail_at = 15;
	s.out_gain[0] = 0.5;
	assert(sync_mix(&b, &s, true) < 0 && writes == 15);
	assert(!sync_mix(&b, &s, true) && writes == 293);
	check_write(291, 0x17, 1, 1);
	check_write(292, 0x12, 0x1000, 0x3e0);
}

int main(void)
{
	assert(bf_usb_id(0x2a39, 0x3fc7) && bf_usb_id(0x0424, 0x3fc7));
	assert(!bf_usb_id(0x2a39, 0x3fc0) && !bf_usb_id(0x2a39, 0x3fa0));
	assert(!bf_usb_id(0x1234, 0x3fc7));
	check_reads();
	check_mix();
	puts("test_babyface: ok");
}
