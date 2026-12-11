import colorMixFallback from './scripts/postcss-color-mix-fallback.js'

export default {
  plugins: [
    (await import('tailwindcss')).default(),
    (await import('autoprefixer')).default(),
    colorMixFallback(),   // plain-colour fallbacks for browsers before Chrome 111 (Windows 7/8.1 stop at Chrome 109)
  ],
}
