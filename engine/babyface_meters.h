#ifndef OPENFACE_MIXER_BABYFACE_METERS_H
#define OPENFACE_MIXER_BABYFACE_METERS_H

#include <endian.h>
#include <errno.h>
#include <math.h>

#include "backend.h"

/* Interface 1, bulk IN 0x85. See TotalControl's Babyface classic protocol
 * and Ismaïl Bahloul's TuxMix babyface_meters.rs for the Pro. One block of
 * powers followed by peaks, each with 10 (Pro: 12) inputs, 14 playback and
 * 14 output slots. Skip the last two FX slots of each 14-slot bank. */
static inline int babyface_meters(struct ofm_shm *s, const unsigned char *data,
				  int bytes, int inputs)
{
	int slots = inputs + 28;
	if (bytes != 12 * slots)
		return -EMSGSIZE;
	for (int slot = 0; slot < slots - 2; slot++) {
		if (slot == inputs + 12 || slot == inputs + 13)
			continue;
		uint64_t power;
		uint32_t peak;
		memcpy(&power, data + 8 * slot, sizeof(power));
		memcpy(&peak, data + 8 * slots + 4 * slot, sizeof(peak));
		power = le64toh(power);
		peak = le32toh(peak);
		if (inputs == 10) {
			if (power <= 31)
				power = 0;
			if (peak <= 31)
				peak = 0;
		} else {
			peak &= ~15u;   /* Pro flags */
		}
		float p = peak / 0x1p27f;
		float rms = sqrt(power / 0x1p55);
		if (slot < inputs + 12) {
			int k = slot < inputs ? slot : OFM_N_IN + slot - inputs;
			raise_peak(&s->peak_src[k], p);
			raise_peak(&s->rms_src[k], rms);
		} else {
			raise_peak(&s->peak_out[slot - inputs - 14], p);
			raise_peak(&s->rms_out[slot - inputs - 14], rms);
		}
	}
	return 0;
}
#endif
