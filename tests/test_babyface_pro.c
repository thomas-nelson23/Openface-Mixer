/* Exercise both ALSA layouts without opening a device. */
#include <assert.h>
#include <sys/ioctl.h>
#include <sound/asound.h>
#include <string.h>

static int writes, ids;
static long values[301][2];
static int fake_ioctl(int fd, unsigned long op, void *arg)
{
	if (op == SNDRV_CTL_IOCTL_ELEM_INFO) {
		struct snd_ctl_elem_info *info = arg;
		const char *name = (char *)info->id.name;
		info->id.numid = ++ids;
		info->type = SNDRV_CTL_ELEM_TYPE_INTEGER;
		info->access = SNDRV_CTL_ELEM_ACCESS_READWRITE;
		info->count = fd == 1 ? 1 : 2;
		info->value.integer.max = fd == 1 ? 65536 : (ids-1)%15 == 0 ? 193 :
			(ids-1)%15 <= 4 ? 0x2d41 : 0x4000;
		if (fd == 1 && ids == 52)
			assert(!strcmp(name, "Mic-AN1-PH3 Playback Volume"));
		if (fd == 1 && ids == 300)
			assert(!strcmp(name, "PCM-ADAT8-ADAT8 Playback Volume"));
		if (fd == 2 && ids == 25)
			assert(!strcmp(name, "PB1 Playback Volume") && info->id.index == 22);
		return 0;
	}
	if (op == SNDRV_CTL_IOCTL_ELEM_READ) {
		struct snd_ctl_elem_value *v = arg;
		memcpy(v->value.integer.value, values[v->id.numid], sizeof(values[0]));
		return 0;
	}
	assert(op == SNDRV_CTL_IOCTL_ELEM_WRITE);
	struct snd_ctl_elem_value *v = arg;
	assert(v->id.numid && v->id.numid <= 300);
	memcpy(values[v->id.numid], v->value.integer.value, sizeof(values[0]));
	writes++;
	return 0;
}

#define ioctl fake_ioctl
#include "../engine/babyface_pro.c"
#undef ioctl

static void check_meters(void)
{
	struct ofm_shm s = {0};
	unsigned char packet[480] = {0};
	/* Half-scale RMS and quarter-scale peak with all flag bits set. */
	for (int i = 0; i < 40; i++) {
		packet[8*i + 6] = 0x20;
		packet[320 + 4*i + 3] = 2;
		packet[320 + 4*i] = 15;
	}
	assert(babyface_meters(&s, packet, 479, 12) == -EMSGSIZE && !s.peak_src[0]);
	assert(babyface_meters(&s, packet, 480, 12) == 0);
	for (int i = 0; i < 12; i++) {
		assert(s.rms_src[i] == 0.5f && s.peak_src[i] == 0.25f);
		assert(s.rms_src[OFM_N_IN+i] == 0.5f && s.peak_src[OFM_N_IN+i] == 0.25f);
		assert(s.rms_out[i] == 0.5f && s.peak_out[i] == 0.25f);
	}
	assert(!s.peak_src[12] && !s.peak_src[OFM_N_IN+12] && !s.peak_out[12]);
	memset(packet, 0, sizeof(packet));
	packet[320 + 4*12 + 3] = 8;
	packet[320 + 4*26 + 3] = 4;
	assert(babyface_meters(&s, packet, 480, 12) == 0);
	assert(s.peak_src[OFM_N_IN] == 1 && s.peak_out[0] == 0.5f);
	assert(s.peak_src[0] == 0.25f && s.rms_out[0] == 0.5f);
}

int main(void)
{
	check_meters();
	struct ofm_shm s = {0};
	struct babyface b = { .model = PRO_CC, .fd = 1 };
	s.gain[2][0] = 0.5;
	s.gain[2][OFM_N_IN] = 1;
	s.gain[3][OFM_N_IN+1] = 0.25;
	s.gain[11][OFM_N_IN+11] = 1;
	s.out_gain[2] = s.out_gain[3] = 0.1;
	assert(controls(&b) && ids == 300);
	assert(sync_mix(&b, &s, true) == 0 && writes == 300);
	assert(values[52][0] == 16384 && values[300][0] == 32768);
	assert(sync_mix(&b, &s, false) == 0 && writes == 300);
	b.model = PRO_NATIVE;
	b.fd = 2;
	ids = writes = 0;
	assert(controls(&b) && ids == 90);
	assert(sync_mix(&b, &s, true) == 0 && writes == 90);
	assert(values[16][0] == 141 && values[16][1] == 141);
	assert(values[17][0] == 4096 && values[17][1] == 0);
	assert(values[25][0] == 8192 && values[25][1] == 2048);
	assert(values[90][1] == 8192 && routes(&b) == 4);
	assert(!s.dev_status);
	s.gain[2][OFM_N_IN+1] = 1;
	assert(sync_mix(&b, &s, false) == 0 && s.dev_status && writes == 90);
	s.out_gain[2] = s.out_gain[3] = 0;
	assert(sync_mix(&b, &s, false) == 0 && writes == 91);
	assert(!values[16][0] && !values[16][1]);
	assert(master(1) == 181 && master(2) == 193 && master(0) == 0);
	/* OUT: own-write echoes are ignored, wheel turns coalesce and the
	 * GUI adopts the final position without writing back to ALSA. */
	panel_event(&b, &s, 16);
	assert(!s.panel[1][0]);
	values[16][0] = values[16][1] = 155;
	panel_event(&b, &s, 16);
	assert((uint16_t)s.panel[1][0] == 155);
	assert(sync_mix(&b, &s, false) == 0 && writes == 91);
	s.panel_ack[1][0] = s.panel[1][0];
	values[16][0] = values[16][1] = 141;
	panel_event(&b, &s, 16);
	assert(s.panel[1][0] != s.panel_ack[1][0]);
	assert(sync_mix(&b, &s, false) == 0 && writes == 91);
	s.out_gain[2] = s.out_gain[3] = 0.1f;
	s.panel_ack[1][0] = s.panel[1][0];
	assert(sync_mix(&b, &s, false) == 0 && writes == 91 && !s.panel[1][0]);
	/* A later software mute still reaches the hardware. */
	s.out_gain[2] = s.out_gain[3] = 0;
	assert(sync_mix(&b, &s, false) == 0 && writes == 92 && !values[16][0]);
	/* MIX: AN1 -> PH. A rejected change restores the protected send. */
	values[17][0] = values[17][1] = 123;
	panel_event(&b, &s, 17);
	assert((uint16_t)s.panel[1][1] == 123);
	s.panel_ack[1][1] = s.panel[1][1];
	assert(sync_mix(&b, &s, false) == 0 && writes == 93);
	assert(values[17][0] == 4096 && !values[17][1]);
	values[16][0] = 42;
	panel_event(&b, &s, 16);
	assert(!s.panel[1][0]); /* balance */
	values[16][1] = 42;
	panel_event(&b, &s, 16);
	assert(sync_mix(&b, &s, true) == 0 && !s.panel[1][0]);
	puts("test_babyface_pro: ok");
}
