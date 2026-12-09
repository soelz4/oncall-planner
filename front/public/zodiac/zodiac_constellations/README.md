# Zodiac constellation PNGs

12 separate transparent RGBA PNGs, each 4096 × 4096 pixels.
White/silver stars and straight connecting lines, designed for a dark website background.
No text or labels are baked into the individual images.

## Files

- `01-aries-farvardin.png` — Aries / حمل / فروردین
- `02-taurus-ordibehesht.png` — Taurus / ثور / اردیبهشت
- `03-gemini-khordad.png` — Gemini / جوزا / خرداد
- `04-cancer-tir.png` — Cancer / سرطان / تیر
- `05-leo-mordad.png` — Leo / اسد / مرداد
- `06-virgo-shahrivar.png` — Virgo / سنبله / شهریور
- `07-libra-mehr.png` — Libra / میزان / مهر
- `08-scorpius-aban.png` — Scorpius / عقرب / آبان
- `09-sagittarius-azar.png` — Sagittarius / قوس / آذر
- `10-capricornus-dey.png` — Capricornus / جدی / دی
- `11-aquarius-bahman.png` — Aquarius / دلو / بهمن
- `12-pisces-esfand.png` — Pisces / حوت / اسفند

## Website example

```html
<img src="/images/zodiac/01-aries-farvardin.png"
     alt="Aries constellation — فروردین"
     width="320" height="320" loading="lazy" decoding="async">
```

Display at any smaller square size while preserving aspect ratio. The transparent margins are consistent across the set.

## Diagram method

Real star coordinates and one conventional set of constellation connections from d3-celestial were projected stereographically, independently centered and scaled to the same maximum extent. Celestial north is up and east is left. Node sizes vary modestly with stellar magnitude. These are decorative standalone charts, not a shared-scale map of the sky. Different atlases may connect stars differently.

The Persian-month labels indicate the customary zodiac-sign association (فروردین → Aries through اسفند → Pisces), not the Sun’s current astronomical passage through constellation boundaries.

## Source and attribution

Line data: https://github.com/ofrohn/d3-celestial/blob/master/data/constellations.lines.json
Stellar data: https://github.com/ofrohn/d3-celestial/blob/master/data/stars.6.json
Repository: https://github.com/ofrohn/d3-celestial
Original data project copyright (c) 2015, Olaf Frohn; BSD-3-Clause.
Keep THIRD_PARTY_NOTICES.txt with redistributed assets.

Rendered and packaged 2026-10-11.
