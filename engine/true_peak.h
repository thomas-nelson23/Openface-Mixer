/*
 * True peak: the level the waveform reaches between its samples, which a sample peak misses (by
 * up to 3 dB on a tone at a quarter of the sample rate). As ITU-R BS.1770 Annex 2 describes, the
 * signal is oversampled to at least 176.4 kHz (four times at 44.1 and 48 kHz, twice at 88.2 and
 * 96 kHz, not at all above) and the highest absolute value is taken. The interpolator is a
 * Kaiser-windowed sinc, 16 taps for each point between two samples; the samples themselves
 * count too, so a true peak is never below the sample peak.
 */
#ifndef OPENFACE_MIXER_TRUE_PEAK_H
#define OPENFACE_MIXER_TRUE_PEAK_H

#include <math.h>
#include <stdbool.h>
#include <string.h>

#define TP_TAPS  16
#define TP_BLOCK 64                     /* samples per tp_block() call, a multiple of any vector */

struct true_peak {                      /* one channel: the last samples of the block before */
	float history[TP_TAPS - 1];
	bool silent;                    /* they are all zero */
};

static float tp_coef[3][TP_TAPS];

static double tp_bessel_i0(double x)
{
	double sum = 1.0, term = 1.0;
	for (int k = 1; k < 32; k++) {
		term *= (x / (2.0 * k)) * (x / (2.0 * k));
		sum += term;
	}
	return sum;
}

/* Call once, before tp_block(). */
static void tp_init(void)
{
	const double beta = 6.0, half = TP_TAPS / 2.0;
	for (int p = 0; p < 3; p++) {
		double sum = 0.0, c[TP_TAPS];
		for (int t = 0; t < TP_TAPS; t++) {
			/* distance from tap t to the point (p + 1)/4 after the tap in the middle */
			double x = t - (half - 1.0) - (p + 1) / 4.0;
			c[t] = sin(M_PI * x) / (M_PI * x) *
			       tp_bessel_i0(beta * sqrt(1.0 - (x / half) * (x / half)));
			sum += c[t];
		}
		for (int t = 0; t < TP_TAPS; t++)
			tp_coef[p][t] = (float)(c[t] / sum);
	}
}

/* How many times to oversample audio at this sample rate: 4, 2 or 1. */
static int tp_oversample(unsigned int rate)
{
	return rate < 88200 ? 4 : rate < 176400 ? 2 : 1;
}

/* The true peak (linear, 1.0 = full scale) of the next TP_BLOCK samples of a channel. */
static float tp_block(struct true_peak *s, const float *in, int oversample)
{
	float x[TP_TAPS - 1 + TP_BLOCK], y[TP_BLOCK], peak = 0.0f;

	for (int n = 0; n < TP_BLOCK; n++)
		peak = fabsf(in[n]) > peak ? fabsf(in[n]) : peak;
	if (oversample == 1 || (peak == 0.0f && s->silent))
		return peak;
	memcpy(x, s->history, sizeof(s->history));
	memcpy(x + TP_TAPS - 1, in, TP_BLOCK * sizeof(float));
	/* the points at 1/4, 1/2 and 3/4, or the one at 1/2 */
	for (int p = oversample == 2 ? 1 : 0; p < 3; p += oversample == 2 ? 2 : 1) {
		memset(y, 0, sizeof(y));
		for (int t = 0; t < TP_TAPS; t++)
			for (int n = 0; n < TP_BLOCK; n++)
				y[n] += tp_coef[p][t] * x[n + t];
		for (int n = 0; n < TP_BLOCK; n++)
			peak = fabsf(y[n]) > peak ? fabsf(y[n]) : peak;
	}
	memcpy(s->history, x + TP_BLOCK, sizeof(s->history));
	s->silent = true;
	for (int t = 0; t < TP_TAPS - 1; t++)
		s->silent = s->silent && s->history[t] == 0.0f;
	return peak;
}

#endif
