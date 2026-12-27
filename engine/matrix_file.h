/*
 * matrix.bin: the mix the engine starts with while the GUI is not running. The GUI writes it
 * with every save (config.matrix_file_bytes).
 */
#ifndef OPENFACE_MIXER_MATRIX_FILE_H
#define OPENFACE_MIXER_MATRIX_FILE_H

#include <stdbool.h>

#include "shm_layout.h"

/* Loads the mix and device settings in path into s. Returns 0, -ENOENT if there is no file, or
 * -EINVAL if it is not a complete matrix.bin in a format this engine knows; s is then left as
 * it was, so nothing from such a file can reach the hardware. */
int ofm_matrix_load(struct ofm_shm *s, const char *path);

/* The mix of a fresh install: playback n to output n and no device settings, with the output
 * masters at 0 dB, or off with outputs_off, so that an interface whose own levels are not known
 * is never suddenly loud (the same as config.fresh_state() in the GUI). */
void ofm_matrix_default(struct ofm_shm *s, bool outputs_off);

#endif
