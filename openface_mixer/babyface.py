"""Write-only preamp controls on the original Babyface in proprietary USB mode."""

# The position after "unchanged" encodes the hardware gain index plus one.
GAINS = (None, 0, *range(9, 61, 3))


def upgrade_settings(hw):
    """Keep only explicit, valid settings. None leaves the control untouched."""
    hw = hw if isinstance(hw, dict) else {}

    def pair(key, valid):
        values = hw.get(key)
        if not isinstance(values, list) or len(values) != 2:
            return [None, None]
        return [v if valid(v) else None for v in values]

    return {
        "gain": pair("gain", lambda v: type(v) is int and v in GAINS),
        "p48": pair("p48", lambda v: isinstance(v, bool)),
        "hiz": hw.get("hiz") if isinstance(hw.get("hiz"), bool) else None,
    }


def config_word(hw):
    """Low bytes are AN 1/2 gain indices. High bytes are the value and mask for 0x17."""
    word = GAINS.index(hw["gain"][0]) | GAINS.index(hw["gain"][1]) << 8
    for bit, on in ((0, hw["p48"][0]), (1, hw["p48"][1]), (5, hw["hiz"])):
        if on is not None:
            word |= 1 << (24 + bit)
            if on:
                word |= 1 << (16 + bit)
    return word
