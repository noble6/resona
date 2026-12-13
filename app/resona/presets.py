"""Sound profiles, listening-device overlays, EQ presets and app → profile rules."""

DEFAULTS = {
    "enable": 1, "preamp": 0, "output": 0,
    "eq_on": 1, **{f"eq{i}": 0 for i in range(10)},
    "bass_on": 1, "bass_amt": 0.45, "bass_freq": 100, "bass_punch": 0.3,
    "clar_on": 1, "clar_amt": 0.3,
    "voice_on": 0, "voice_amt": 0.5,
    "stage_on": 1, "stage_width": 1.25, "stage_depth": 0.2,
    "xfeed_on": 0, "xfeed_amt": 0.5,
    "amb_on": 0, "amb_mix": 0.2, "amb_size": 0.4, "amb_damp": 0.5,
    "lev_on": 0, "lev_amt": 0.6, "lev_target": -16,
    "loud_on": 1, "loud_amt": 0.6,
    "lim_on": 1, "lim_ceil": -0.5,
    "sysvol_db": 0,
    "ieq_on": 0, "ieq_amt": 0.5, "ieq_target": 0,
    "tube_on": 0, "tube_drive": 0.3,
    "hrtf_on": 0, "hrtf_angle": 30, "hrtf_amt": 1.0,
    "corr_on": 0, "corr_preamp": 0,
    "upmix_on": 1, "upmix_center": 0.7, "upmix_surr": 0.6, "upmix_lfe": 0.5,
    "layout": 0,
    "bass_type": 0,
    "eq_mode": 0, **{f"eq{i}": 0 for i in range(10, 31)},
}

# keys that describe *the sound*, i.e. what profiles / per-device memory / user presets store
SOUND_KEYS = [k for k in DEFAULTS if k not in ("sysvol_db", "layout", "enable")]

IEQ_TARGETS = ["Balanced", "Warm", "Focused", "Bright"]

# Graphic EQ layouts (engine EQ_MODES in resona_dsp.c): classic, 2/3 octave, ISO 1/3 octave
EQ_MODES = [
    {"name": "10 bands", "freqs": [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000], "q": 1.1},
    {"name": "15 bands", "freqs": [25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300, 10000, 16000],
     "q": 1.8},
    {"name": "31 bands", "freqs": [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
                                   1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000,
                                   20000], "q": 3.2},
]
EQ_MAX_BANDS = 31
# Dense grid that stores the continuous EQ response across band-layout switches.
EQ_CURVE_POINTS = 160


def eq_resample(freqs: list, gains: list, target: list) -> list[float]:
    """Carry a band curve to other band centres (linear in log frequency, ends held)."""
    import math
    xs = [math.log10(f) for f in freqs]
    out = []
    for f in target:
        x = math.log10(f)
        if x <= xs[0]:
            g = gains[0]
        elif x >= xs[-1]:
            g = gains[-1]
        else:
            k = next(i for i in range(1, len(xs)) if xs[i] >= x)
            t = (x - xs[k - 1]) / (xs[k] - xs[k - 1])
            g = gains[k - 1] + (gains[k] - gains[k - 1]) * t
        out.append(round(max(-15.0, min(15.0, g)), 2))
    return out


def eq_values(gains10: list, mode: int) -> dict:
    """A 10-point EQ curve (presets, profiles) laid out on the bands of `mode`; unused bands are 0."""
    mode = mode if 0 <= mode < len(EQ_MODES) else 0
    bands = list(gains10) if mode == 0 else eq_resample(EQ_MODES[0]["freqs"], gains10, EQ_MODES[mode]["freqs"])
    bands += [0.0] * (EQ_MAX_BANDS - len(bands))
    return {f"eq{i}": g for i, g in enumerate(bands)}

# DeepBass voicings, same order as the engine (BASS_VOICES in resona_dsp.c)
BASS_TYPES = ["Balanced", "Sub Boost", "Punchy", "Warm"]

EQ_PRESETS = {
    "Flat":        [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Bass Boost":  [6, 5, 3.5, 1.5, 0, 0, 0, 0, 0, 0],
    "Warm":        [3, 2.5, 1.5, 0.5, 0, -0.5, -1, -1, 0, 0.5],
    "V-Shape":     [4.5, 3.5, 1.5, -0.5, -2, -2, -0.5, 1.5, 3.5, 4.5],
    "Vocal":       [-2, -1.5, -0.5, 1, 2.5, 3, 2.5, 1.5, 0, -1],
    "Treble":      [0, 0, 0, 0, 0, 0.5, 1.5, 3, 4.5, 5.5],
    "Rock":        [4, 3, 1.5, -0.5, -1, 0, 1.5, 3, 3.5, 3.5],
    "Electronic":  [5, 4, 1.5, 0, -1.5, 0, 0.5, 1.5, 3.5, 4],
    "Hip-Hop":     [5.5, 4.5, 2, 1.5, -0.5, -0.5, 1, 0, 1, 2],
    "Jazz":        [2.5, 2, 1, 1.5, -1, -1, 0, 1, 2, 2.5],
    "Classical":   [3, 2.5, 1.5, 1, -0.5, -0.5, 0, 1.5, 2, 2.5],
    "Acoustic":    [3, 2.5, 2, 1, 1.5, 1, 2, 2.5, 2, 1],
    "Podcast":     [-6, -4, -1, 1, 2, 2.5, 2.5, 1.5, 0, -2],
    "Footsteps":   [-2, -2, -1, 0, 0, 1, 3.5, 4.5, 2.5, 0],
}

# name: (description, shape, params)
PROFILES = {
    "Dynamic": ("Balanced lift for everything", "cookie9", {
        "bass_type": 0,
        "bass_on": 1, "bass_amt": 0.45, "bass_punch": 0.3, "clar_on": 1, "clar_amt": 0.3,
        "voice_on": 0, "stage_on": 1, "stage_width": 1.25, "stage_depth": 0.2,
        "amb_on": 0, "lev_on": 0, "loud_on": 1, "loud_amt": 0.6, "lim_ceil": -0.5,
        "ieq_on": 1, "ieq_amt": 0.4, "ieq_target": 0, "tube_on": 0, "eq": "Flat",
    }),
    "Music": ("Rich, wide and detailed", "flower8", {
        "bass_type": 0,
        "bass_on": 1, "bass_amt": 0.55, "bass_punch": 0.35, "clar_on": 1, "clar_amt": 0.35,
        "voice_on": 0, "stage_on": 1, "stage_width": 1.4, "stage_depth": 0.3,
        "amb_on": 0, "lev_on": 0, "loud_on": 1, "loud_amt": 0.6, "lim_ceil": -0.5,
        "ieq_on": 1, "ieq_amt": 0.35, "ieq_target": 1, "tube_on": 1, "tube_drive": 0.2, "eq": "Warm",
    }),
    "Movie": ("Cinematic stage, clear dialogue", "burst12", {
        "bass_type": 1,
        "bass_on": 1, "bass_amt": 0.6, "bass_punch": 0.45, "clar_on": 1, "clar_amt": 0.25,
        "voice_on": 1, "voice_amt": 0.45, "stage_on": 1, "stage_width": 1.6, "stage_depth": 0.55,
        "amb_on": 1, "amb_mix": 0.16, "amb_size": 0.6, "amb_damp": 0.55,
        "lev_on": 1, "lev_amt": 0.5, "lev_target": -16, "loud_on": 1, "loud_amt": 0.7, "lim_ceil": -0.5,
        "ieq_on": 1, "ieq_amt": 0.3, "ieq_target": 2, "tube_on": 0, "eq": "V-Shape",
        "upmix_center": 0.8, "upmix_surr": 0.7, "upmix_lfe": 0.6,
    }),
    "Gaming": ("Pinpoint footsteps & positioning", "clover4", {
        "bass_type": 2,
        "bass_on": 1, "bass_amt": 0.3, "bass_punch": 0.2, "clar_on": 1, "clar_amt": 0.5,
        "voice_on": 1, "voice_amt": 0.2, "stage_on": 1, "stage_width": 1.7, "stage_depth": 0.4,
        "amb_on": 0, "lev_on": 1, "lev_amt": 0.35, "lev_target": -16, "loud_on": 1, "loud_amt": 0.5,
        "lim_ceil": -0.5, "ieq_on": 0, "tube_on": 0, "eq": "Footsteps",
        "upmix_center": 0.5, "upmix_surr": 0.8, "upmix_lfe": 0.4,
    }),
    "Voice": ("Podcasts, calls & lectures", "pill", {
        "bass_type": 0,
        "bass_on": 0, "clar_on": 1, "clar_amt": 0.25, "voice_on": 1, "voice_amt": 0.8,
        "stage_on": 1, "stage_width": 0.9, "stage_depth": 0.0, "amb_on": 0,
        "lev_on": 1, "lev_amt": 0.8, "lev_target": -16, "loud_on": 1, "loud_amt": 0.5, "lim_ceil": -1,
        "ieq_on": 1, "ieq_amt": 0.5, "ieq_target": 2, "tube_on": 0, "eq": "Podcast",
        "upmix_center": 1.0, "upmix_surr": 0.2, "upmix_lfe": 0.2,
    }),
    "Night": ("Quiet listening, no surprises", "moon", {
        "bass_type": 3,
        "bass_on": 1, "bass_amt": 0.35, "bass_punch": 0.1, "clar_on": 1, "clar_amt": 0.2,
        "voice_on": 1, "voice_amt": 0.4, "stage_on": 1, "stage_width": 1.1, "stage_depth": 0.1,
        "amb_on": 0, "lev_on": 1, "lev_amt": 1.0, "lev_target": -22, "loud_on": 1, "loud_amt": 0.9,
        "lim_ceil": -3, "ieq_on": 1, "ieq_amt": 0.4, "ieq_target": 0, "tube_on": 0, "eq": "Flat",
        "upmix_lfe": 0.25,
    }),
    "Pure": ("Untouched. Just the limiter", "circle", {
        "bass_type": 0,
        "bass_on": 0, "clar_on": 0, "voice_on": 0, "stage_on": 0, "stage_width": 1.0, "stage_depth": 0.0,
        "amb_on": 0, "lev_on": 0, "loud_on": 0, "xfeed_on": 0, "hrtf_on": 0, "ieq_on": 0, "tube_on": 0,
        "lim_ceil": -0.3, "eq": "Flat", "upmix_on": 0,
    }),
}

# Listening-device overlays: applied after the profile.
DEVICE_MODES = {
    "headphones": {"bass_freq": 90},
    "speakers": {"xfeed_on": 0, "hrtf_on": 0, "bass_freq": 90},
    # small laptop drivers can't move air below ~150 Hz: lean on psychoacoustic bass
    "laptop": {"xfeed_on": 0, "hrtf_on": 0, "bass_freq": 170, "_bass_amt_min": 0.7, "_width_boost": 0.15},
}
# headphone spatial flavour per profile: virtual speakers (HRTF) for films & games, crossfeed for music
HEADPHONE_SPATIAL = {"Movie": "hrtf", "Gaming": "hrtf", "Music": "xfeed", "Dynamic": "xfeed", "Night": "xfeed"}

# Per-app automatic profiles (matched against application.process.binary / application.name)
APP_RULES_DEFAULT = {
    "spotify": "Music", "rhythmbox": "Music", "elisa": "Music", "strawberry": "Music", "cider": "Music",
    "tidal-hifi": "Music", "amberol": "Music", "lollypop": "Music", "deadbeef": "Music", "audacious": "Music",
    "mpv": "Movie", "vlc": "Movie", "celluloid": "Movie", "totem": "Movie", "haruna": "Movie", "kodi": "Movie",
    "stremio": "Movie", "jellyfin": "Movie", "plex": "Movie", "smplayer": "Movie",
    "steam": "Gaming", "wine": "Gaming", "wine64-preloader": "Gaming", "gamescope": "Gaming", "lutris": "Gaming",
    "heroic": "Gaming", "aces": "Gaming", "war thunder": "Gaming", "retroarch": "Gaming", "minecraft": "Gaming", "java": "Gaming",
    "discord": "Voice", "vesktop": "Voice", "zoom": "Voice", "teams": "Voice", "skype": "Voice",
    "telegram-desktop": "Voice", "signal-desktop": "Voice", "slack": "Voice",
}


def profile_params(name: str, device: str, eq_mode: int = 0) -> dict:
    _, _, p = PROFILES.get(name, PROFILES["Dynamic"])
    # Profiles own effect settings, not routing, gain, headphone correction or the EQ layout.
    keep = {"enable", "preamp", "output", "sysvol_db", "layout", "corr_on", "corr_preamp", "eq_mode"}
    out = {k: v for k, v in DEFAULTS.items() if k not in keep}
    out.update({k: v for k, v in p.items() if k != "eq"})
    eq = EQ_PRESETS.get(p.get("eq", "Flat"), EQ_PRESETS["Flat"])
    out.update(eq_values(eq, int(eq_mode)))
    dev = DEVICE_MODES.get(device, {})
    for k, v in dev.items():
        if not k.startswith("_"):
            out[k] = v
    if device == "headphones" and name != "Pure":
        mode = HEADPHONE_SPATIAL.get(name)
        out["hrtf_on"] = 1 if mode == "hrtf" else 0
        out["xfeed_on"] = 1 if mode == "xfeed" else 0
        out["xfeed_amt"] = 0.45
    if name != "Pure":
        if "_bass_amt_min" in dev and out.get("bass_on"):
            out["bass_amt"] = max(out.get("bass_amt", 0), dev["_bass_amt_min"])
            out["bass_punch"] = min(out.get("bass_punch", 0), 0.15)
        if "_width_boost" in dev and out.get("stage_on"):
            out["stage_width"] = min(2.0, out.get("stage_width", 1) + dev["_width_boost"])
    else:
        out["xfeed_on"] = 0
    return out
