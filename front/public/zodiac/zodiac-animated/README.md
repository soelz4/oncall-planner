# Zodiac — Star Flow
12 separate zodiac-figure animations, each 512 × 512 pixels.
6 seconds per loop, 20 frames per second, 120 frames, repeat forever.

## Versions
- dark-background/: smooth glow on a dark navy background (#080f1c).
- transparent/: transparent canvas; light-colored line art with dark-matted edge pixels, optimized for dark website surfaces.
GIF supports one-bit transparency, so its soft edge treatment differs from the original RGBA PNGs. Use the dark-background version for the smoothest glow.

The figures keep their original geometry. Animation adds a slow light wave across the linework, independently twinkling stars, and small traveling lights along detected connections. There are no flashing full-screen effects or moving figure parts.

Files run in Persian-month order: Aries/Farvardin, Taurus/Ordibehesht, Gemini/Khordad, Cancer/Tir, Leo/Mordad, Virgo/Shahrivar, Libra/Mehr, Scorpio/Aban, Sagittarius/Azar, Capricorn/Dey, Aquarius/Bahman, Pisces/Esfand.

Use:
<img src="/images/zodiac/transparent/01-aries-farvardin-transparent.gif"
     alt="Aries ram — animated stars" width="320" height="320"
     loading="lazy">

Individual GIF files have no text.
For reduced-motion preferences, serve the static PNG from the original figure set.
Native compositions rendered with Higgsedit; GIF exports verified for frame count, duration, transparency and loop continuity.

Web exports use a compact palette to reduce file size. Full six-second motion is preserved at 20 fps.

## Archive repair note
The previous downloaded archive was truncated before its ZIP directory.
The 12 dark and first 11 transparent GIFs have been extracted and checked against their original CRC-32 checksums.
The 12th transparent GIF (Pisces/Esfand) was incomplete and has been reconstructed from its intact dark-background animation, keeping 512 x 512, 120 frames, 50 ms per frame, looping, and transparent background.
