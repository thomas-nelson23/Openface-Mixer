/* Optional snd-fireface-uc transport for the original Babyface. */
#ifndef OPENFACE_MIXER_BABYFACE_HWDEP_H
#define OPENFACE_MIXER_BABYFACE_HWDEP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

static inline bool bf_usb_id(unsigned vendor, unsigned product)
{
	return (vendor == 0x2a39 || vendor == 0x0424) && product == 0x3fc7;
}

/* Returns a file descriptor to close(2), or a negative errno. */
int bf_hwdep_open(void);
int bf_hwdep_rate(int fd);
int bf_hwdep_node(int fd, char *name, size_t size);
int bf_hwdep_write(int fd, uint8_t req, uint16_t val, uint16_t idx);
/* Only one reader may consume the driver's meter queue. */
struct ofm_shm;
int bf_hwdep_meters(int fd, struct ofm_shm *s);

#endif
