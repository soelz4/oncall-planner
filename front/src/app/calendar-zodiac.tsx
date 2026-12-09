import Image from "next/image";
import { useId, type CSSProperties, type ReactNode } from "react";

const signs = [
  ["aries-farvardin", "فروردین", "حمل"],
  ["taurus-ordibehesht", "اردیبهشت", "ثور"],
  ["gemini-khordad", "خرداد", "جوزا"],
  ["cancer-tir", "تیر", "سرطان"],
  ["leo-mordad", "مرداد", "اسد"],
  ["virgo-shahrivar", "شهریور", "سنبله"],
  ["libra-mehr", "مهر", "میزان"],
  ["scorpius-aban", "آبان", "عقرب"],
  ["sagittarius-azar", "آذر", "قوس"],
  ["capricornus-dey", "دی", "جدی"],
  ["aquarius-bahman", "بهمن", "دلو"],
  ["pisces-esfand", "اسفند", "حوت"],
] as const;

export default function CalendarZodiac({ month, children }: { month: number; children: ReactNode }) {
  const lightFilterId = useId();
  const sign = signs[month - 1];
  if (!sign) return children;
  return <div className={`calendar-sky month-tone-${month}`} style={{ "--zodiac-light-filter": `url("#${lightFilterId}")` } as CSSProperties}>
    <svg className="calendar-zodiac-filters" width="0" height="0" aria-hidden="true" focusable="false">
      <defs>
        <filter id={lightFilterId} x="0" y="0" width="100%" height="100%" colorInterpolationFilters="sRGB">
          {/* Turn dark matte edges into soft alpha; keep bright stars legible on cream. */}
          <feColorMatrix type="matrix" values="0 0 0 0 .36  0 0 0 0 .25  0 0 0 0 .32  .5 1 .5 0 0" result="ink" />
          <feComposite in="ink" in2="SourceGraphic" operator="in" />
        </filter>
      </defs>
    </svg>
    <div className="calendar-sky-copy">
      <svg className="calendar-copy-contours" viewBox="0 0 640 180" fill="none" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">
        <path d="M-20 155C160 150 110 25 310 40S500 90 680-30" />
        <path d="M-20 180C180 170 145 45 330 60S525 110 680-5" />
        <path d="M-20 205C200 195 175 65 350 80S550 130 680 20" />
      </svg>
      {children}
      <span className="calendar-zodiac-caption"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z" /></svg>صورت فلکی {sign[1]}<b>·</b>{sign[2]}</span>
    </div>
    <div className="calendar-zodiac-art" aria-hidden="true">
      <picture key={month} className="calendar-zodiac-figure">
        <source media="(prefers-reduced-motion: no-preference)" type="image/gif" srcSet={`/zodiac/zodiac-animated/transparent/${String(month).padStart(2, "0")}-${sign[0]}-transparent.gif`} />
        <Image src={`/zodiac/zodiac_figures/${String(month).padStart(2, "0")}-${sign[0]}-figure.png`} alt="" fill unoptimized className="calendar-zodiac-image" draggable={false} />
      </picture>
    </div>
  </div>;
}
