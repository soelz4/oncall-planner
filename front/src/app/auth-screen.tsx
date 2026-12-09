"use client";

import Image from "next/image";
import { useState, type FormEventHandler } from "react";
import HoverLogo from "./hover-logo";
import ThemeToggle from "./theme-toggle";
import styles from "./auth-screen.module.css";

type AuthScreenProps = {
  loading: boolean;
  initialized: boolean;
  pending: boolean;
  error: string;
  onSubmit: FormEventHandler<HTMLFormElement>;
};

export default function AuthScreen({ loading, initialized, pending, error, onSubmit }: AuthScreenProps) {
  const [showPassword, setShowPassword] = useState(false);

  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <div className={styles.brand}>
          <HoverLogo />
          <span>برنامه‌ریز آنکال</span>
        </div>
        <ThemeToggle />
      </header>

      <div className={styles.card}>
        <section className={styles.panel} aria-labelledby="login-title">
          <h1 id="login-title">ورود به حساب کاربری</h1>
          {loading ? (
            <p className={styles.status} role="status">
              <span className={`loading-spinner ${styles.spinner}`} aria-hidden="true" />
              در حال بررسی ورود…
            </p>
          ) : !initialized ? (
            <div className={styles.recovery}>
              <p className={styles.error} role="alert">{error}</p>
              <button className="retry-button" type="button" onClick={() => window.location.reload()}>
                تلاش دوباره
              </button>
            </div>
          ) : (
            <form className={styles.form} aria-busy={pending} onSubmit={onSubmit}>
              <div className={styles.field}>
                <label htmlFor="login-username">نام کاربری</label>
                <input id="login-username" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} dir="ltr" required />
              </div>
              <div className={styles.field}>
                <label htmlFor="login-password">گذرواژه</label>
                <div className={styles.password}>
                  <input id="login-password" name="password" type={showPassword ? "text" : "password"} autoComplete="current-password" dir="ltr" required />
                  <button
                    className={styles.passwordToggle}
                    type="button"
                    aria-label={showPassword ? "پنهان کردن گذرواژه" : "نمایش گذرواژه"}
                    onClick={() => setShowPassword((visible) => !visible)}
                  >
                    {showPassword ? "پنهان" : "نمایش"}
                  </button>
                </div>
              </div>
              {error && <p className={styles.error} role="alert">{error}</p>}
              <button className={`primary-button ${styles.submit}`} type="submit" disabled={pending}>
                {pending ? "در حال ورود…" : "ورود"}
                <span aria-hidden="true">←</span>
              </button>
            </form>
          )}
        </section>

        <div className={styles.art} aria-hidden="true">
          <div className={styles.orbit} />
          <Image
            src="/zodiac/zodiac_figures/10-capricornus-dey-figure.png"
            className={styles.constellation}
            alt=""
            width={1254}
            height={1254}
            loading="eager"
            unoptimized
          />
        </div>
      </div>
    </main>
  );
}
