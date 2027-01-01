/* Exercise discovery and the snd-fireface-uc ABI without a kernel module. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

static int opens, version = 9, product = 0x3fc7;

static FILE *fake_fopen(const char *path, const char *mode)
{
	static char cards[] = "0 [USB]: USB-Audio - Other\n"
		"1 [Fireface]: FirefaceUSB - Fireface\n"
		"2 [Fireface_1]: FirefaceUSB - Fireface\n";
	static char other[] = "PRODUCT=2a39/3fc0/1\n";
	static char classic[] = "DEVTYPE=usb_device\nPRODUCT=2a39/3fc7/1\n";
	static char name[] = "Babyface (01234567)\n";
	char *data = NULL;
	if (!strcmp(path, "/proc/asound/cards"))
		data = cards;
	if (!strcmp(path, "/sys/class/sound/card1/device/../uevent"))
		data = other;
	if (!strcmp(path, "/sys/class/sound/card2/device/../uevent"))
		data = classic;
	if (!strcmp(path, "/sys/class/sound/card2/device/../product"))
		data = name;
	assert(data);
	return fmemopen(data, strlen(data), mode);
}

static int fake_open(const char *path, int flags)
{
	assert(!strcmp(path, "/dev/snd/hwC2D0"));
	opens++;
	FILE *f = tmpfile();
	assert(f);
	int fd = dup(fileno(f));
	fclose(f);
	return fd;
}

static int fake_ioctl(int fd, unsigned long op, void *arg)
{
	if (op == _IOR('F', 0x10, unsigned char[172])) {
		uint32_t info[43] = { version, 0x15, 0, 12, 12, 14, 14, 26, 512, 0,
				      0x85, 0, 96000, 226, 2, 0, 0x2a39, product };
		memcpy(arg, info, sizeof(info));
		return 0;
	}
	assert(op == _IOWR('F', 0x11, unsigned char[74]));
	uint16_t words[37] = { 0, 0x1234, 0xc3e0 };
	((unsigned char *)words)[0] = 0x12;
	assert(!memcmp(arg, words, sizeof(words)));
	return 0;
}

#define open fake_open
#define fopen fake_fopen
#define ioctl fake_ioctl
#include "../engine/babyface_hwdep.c"
#undef ioctl
#undef fopen
#undef open

static void check_meter(void)
{
	int pair[2];
	assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK, 0, pair) == 0);
	struct ofm_shm s = {0};
	struct {
		uint32_t type, size, seq, flags;
		unsigned char data[456];
	} event = { .type = 3, .size = 456 };
	assert(bf_hwdep_meters(pair[1], &s) == -EAGAIN);
	assert(write(pair[0], &event, sizeof(event)) == sizeof(event));
	event.type = 1;
	for (int i = 1; i <= 2; i++) {
		memset(event.data, 0, sizeof(event.data));
		event.data[304 + 4*i + 3] = 4;
		assert(write(pair[0], &event, sizeof(event)) == sizeof(event));
	}
	assert(bf_hwdep_meters(pair[1], &s) == 0);
	assert(s.peak_src[1] == 0.5 && s.peak_src[2] == 0.5);
	assert(bf_hwdep_meters(pair[1], &s) == -EAGAIN);
	event.size++;
	assert(write(pair[0], &event, sizeof(event)) == sizeof(event));
	assert(bf_hwdep_meters(pair[1], &s) == -EMSGSIZE);
	close(pair[0]);
	assert(bf_hwdep_meters(pair[1], &s) == -ENODEV);
	close(pair[1]);
}

int main(void)
{
	char node[128];
	int fd = bf_hwdep_open();
	assert(opens == 1 && fd >= 0);
	assert(bf_hwdep_rate(fd) == 96000);
	assert(bf_hwdep_node(fd, node, sizeof(node)) == 0);
	assert(!strcmp(node, "alsa_output.usb-RME_Babyface__01234567_"));
	assert(bf_hwdep_write(fd, 0x12, 0x1234, 0xc3e0) == 0);
	close(fd);
	version++;
	assert(bf_hwdep_open() == -EPROTO);
	version--;
	product = 0x3fc0;
	assert(bf_hwdep_open() == -EPROTO);
	check_meter();
	puts("test_babyface_hwdep: ok");
}
