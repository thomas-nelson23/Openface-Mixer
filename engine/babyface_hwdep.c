/* TotalControl's snd-fireface-uc owns the PCM and meter interfaces when loaded.
 * Use its hwdep transport for both EP0 writes and meter events in that case. */
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <unistd.h>

#include "babyface_hwdep.h"
#include "babyface_meters.h"

/* ABI 9, https://github.com/jspx-projects/TotalControl/blob/6ebeba3/kernel/ff-uapi.h
 * The sizes are part of the ioctl numbers. */
struct bf_info {
	uint32_t abi, caps, transport, channels, inputs, outputs, playback, matrix_sources;
	uint32_t meter_bytes, state_ep, meter_ep, status_ep;
	uint32_t rate, firmware, card, pcm, vendor, product;
	unsigned char unused[100];
};
struct bf_request {
	uint8_t request, direction;
	uint16_t value, index, length, flags;
	unsigned char data[64];
};

static int get_info(int fd, struct bf_info *info)
{
	if (ioctl(fd, _IOR('F', 0x10, struct bf_info), info) < 0)
		return errno == ENOTTY ? -EPROTO : -errno;
	/* PCM counts include two extra FX channels in each direction. */
	if (info->abi != 9 || !(info->caps & 1) || !bf_usb_id(info->vendor, info->product) ||
	    info->inputs != 12 || info->playback != 14 || info->outputs != 14)
		return -EPROTO;
	return 0;
}

/* Opening a hwdep node starts the driver's meter stream. Check the USB parent
 * before opening, then recheck the device identity on the actual descriptor. */
static bool classic_card(int card)
{
	char path[96], line[128];
	snprintf(path, sizeof(path), "/sys/class/sound/card%d/device/../uevent", card);
	FILE *f = fopen(path, "r");
	if (!f)
		return false;
	unsigned vid = 0, pid = 0;
	while (fgets(line, sizeof(line), f))
		if (sscanf(line, "PRODUCT=%x/%x/", &vid, &pid) == 2)
			break;
	fclose(f);
	return bf_usb_id(vid, pid);
}

int bf_hwdep_open(void)
{
	FILE *cards = fopen("/proc/asound/cards", "r");
	if (!cards)
		return -ENODEV;
	int card, result = -ENODEV;
	char line[256], path[64];
	while (fgets(line, sizeof(line), cards)) {
		if (!strstr(line, "]: FirefaceUSB -") || sscanf(line, "%d", &card) != 1 ||
		    !classic_card(card))
			continue;
		snprintf(path, sizeof(path), "/dev/snd/hwC%dD0", card);
		int fd = open(path, O_RDWR | O_CLOEXEC | O_NONBLOCK);
		if (fd < 0) {
			result = -errno;
			continue;
		}
		/* Avoid two Openface instances consuming the same event FIFO.
		 * Other applications must also leave this node to one reader. */
		struct bf_info info;
		if (flock(fd, LOCK_EX | LOCK_NB) < 0)
			result = errno == EWOULDBLOCK ? -EBUSY : -errno;
		else
			result = get_info(fd, &info);
		if (!result && info.card != (unsigned)card)
			result = -EPROTO;
		if (!result) {
			result = fd;
			break;
		}
		close(fd);
	}
	fclose(cards);
	return result;
}

int bf_hwdep_rate(int fd)
{
	struct bf_info info;
	int r = get_info(fd, &info);
	return r < 0 ? r : (int)info.rate;
}

/* The driver calls every card "Fireface". The USB product includes the
 * unit number, which udev carries into WirePlumber's default node name. */
int bf_hwdep_node(int fd, char *name, size_t size)
{
	struct bf_info info;
	int r = get_info(fd, &info);
	if (r < 0)
		return r;
	char path[96], serial[32];
	snprintf(path, sizeof(path), "/sys/class/sound/card%u/device/../product", info.card);
	FILE *f = fopen(path, "r");
	if (!f)
		return -errno;
	int end = 0;
	int fields = fscanf(f, "Babyface (%31[0-9])%n", serial, &end);
	fclose(f);
	if (fields != 1 || !end)
		return -ENODEV;
	int n = snprintf(name, size, "alsa_output.usb-RME_Babyface__%s_", serial);
	return n >= 0 && (size_t)n < size ? 0 : -ENOSPC;
}

int bf_hwdep_write(int fd, uint8_t req, uint16_t val, uint16_t idx)
{
	struct bf_request v = { .request = req, .value = val, .index = idx };
	return ioctl(fd, _IOWR('F', 0x11, struct bf_request), &v) < 0 ? -errno : 0;
}

int bf_hwdep_meters(int fd, struct ofm_shm *s)
{
	struct {
		uint32_t type, size, seq, flags;
		unsigned char data[704];
	} event;
	struct pollfd p = { .fd = fd, .events = POLLIN };
	int result = -EAGAIN;
	/* The driver ignores O_NONBLOCK on read. Poll before each record.
	 * One 64 KiB FIFO holds at most 138 complete 472-byte meter events. */
	for (int i = 0; i < 138; i++) {
		if (poll(&p, 1, 0) < 0)
			return -errno;
		if (p.revents & (POLLERR | POLLHUP | POLLNVAL))
			return -ENODEV;
		if (!(p.revents & POLLIN))
			break;
		ssize_t n = read(fd, &event, sizeof(event));
		if (n < 0)
			return -errno;
		if (n < 16 || event.size != (unsigned)n - 16)
			return -EMSGSIZE;
		if (event.type != 1)
			continue;
		/* Keep transients in earlier packets from the same poll. */
		result = babyface_meters(s, event.data, event.size, 10);
		if (result < 0)
			return result;
	}
	return result;
}
