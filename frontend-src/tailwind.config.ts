import type { Config } from 'tailwindcss'
import plugin from 'tailwindcss/plugin'
import twColors from 'tailwindcss/colors'

// ── Theme-able colour scales ────────────────────────────────────────────
// Every Tailwind scale the app uses (bg-violet-100, text-rose-700, ...) is
// exposed as CSS-variable triplets so ONE class works in both themes:
// the dark theme maps each shade to its mirror (50<->950, 100<->900,
// 200<->800, 300<->700, 400<->600, 500 stays). `.scheme-light` re-declares
// the light values for a subtree that must stay light-on-dark regardless
// of theme (the Operation Log console).
const SCALES = ['slate', 'zinc', 'violet', 'rose', 'emerald', 'amber', 'sky', 'pink', 'cyan', 'teal', 'indigo', 'blue', 'red', 'green', 'orange', 'fuchsia', 'yellow', 'purple'] as const
const SHADES = ['50', '100', '200', '300', '400', '500', '600', '700', '800', '900', '950'] as const
const MIRROR: Record<string, string> = { '50': '950', '100': '900', '200': '800', '300': '700', '400': '600', '500': '500', '600': '400', '700': '300', '800': '200', '900': '100', '950': '50' }
const triplet = (hex: string) => {
  const h = hex.replace('#', '')
  return `${parseInt(h.slice(0, 2), 16)} ${parseInt(h.slice(2, 4), 16)} ${parseInt(h.slice(4, 6), 16)}`
}
const scaleColors: Record<string, Record<string, string>> = {}
const lightVars: Record<string, string> = {}
const darkVars: Record<string, string> = {}
for (const name of SCALES) {
  scaleColors[name] = {}
  const pal = (twColors as unknown as Record<string, Record<string, string>>)[name]
  for (const sh of SHADES) {
    scaleColors[name][sh] = `rgb(var(--c-${name}-${sh}) / <alpha-value>)`
    lightVars[`--c-${name}-${sh}`] = triplet(pal[sh])
    darkVars[`--c-${name}-${sh}`] = triplet(pal[MIRROR[sh]])
  }
}
const themePlugin = plugin(({ addBase }) => {
  addBase({ ':root': lightVars, '.dark': darkVars, '.scheme-light': lightVars })
})

// Colors are pulled straight from the existing app's frontend/css/styles.css
// :root block, kept as-is rather than re-themed -- this is a stack
// migration, not a rebrand. Semantic names (success/warning/danger/info)
// match the meanings already in use across admin.js/logs.js/etc.
export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        border: 'var(--border)',
        input: 'var(--input)',
        ring: 'var(--ring)',
        background: 'var(--background)',
        foreground: 'var(--foreground)',
        primary: {
          DEFAULT: 'var(--primary)',
          dark: 'var(--primary-dark)',
          foreground: 'var(--primary-foreground)',
        },
        success: { DEFAULT: 'var(--success)', light: 'var(--success-light)' },
        warning: { DEFAULT: 'var(--warning)', light: 'var(--warning-light)' },
        info: { DEFAULT: 'var(--info)', light: 'var(--info-light)' },
        danger: { DEFAULT: 'var(--danger)', light: 'var(--danger-light)' },
        muted: { DEFAULT: 'var(--muted)', foreground: 'var(--muted-foreground)' },
        card: { DEFAULT: 'var(--card)', foreground: 'var(--card-foreground)' },
        // NOTE: the old map had no 50/600/800, so text-gray-600/800 (used ~15x)
        // silently generated nothing. Complete scale below.
        gray: {
          50: 'var(--gray-50)', 100: 'var(--gray-100)', 200: 'var(--gray-200)', 300: 'var(--gray-300)',
          400: 'var(--gray-400)', 500: 'var(--gray-500)', 600: 'var(--gray-600)', 700: 'var(--gray-700)',
          800: 'var(--gray-800)', 900: 'var(--gray-900)',
        },
        surface: { DEFAULT: 'rgb(var(--surface) / <alpha-value>)', raised: 'rgb(var(--surface-raised) / <alpha-value>)' },
        // ONE semantic status palette used identically by tiles, history rows,
        // pie, flow chart and logs (see index.css for the AA-checked values).
        // Solid button/chip fills keep a dark enough hue for white text in BOTH themes
        // (AA-checked) -- unlike text colours, they do not lighten in dark mode.
        fill: {
          success: 'rgb(var(--fill-success) / <alpha-value>)',
          info: 'rgb(var(--fill-info) / <alpha-value>)',
          warning: 'rgb(var(--fill-warning) / <alpha-value>)',
          danger: 'rgb(var(--fill-danger) / <alpha-value>)',
          primary: 'rgb(var(--fill-primary) / <alpha-value>)',
        },
        st: {
          sent: 'rgb(var(--st-sent) / <alpha-value>)',
          accepted: 'rgb(var(--st-accepted) / <alpha-value>)',
          rejected: 'rgb(var(--st-rejected) / <alpha-value>)',
          executed: 'rgb(var(--st-executed) / <alpha-value>)',
          pending: 'rgb(var(--st-pending) / <alpha-value>)',
        },
        ...scaleColors,
      },
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
      },
      fontFamily: {
        // Self-hosted variable fonts (@fontsource-variable, bundled by Vite: works offline, CSP font-src 'self').
        sans: ['"Manrope Variable"', 'Inter', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
        display: ['"Sora Variable"', '"Manrope Variable"', 'sans-serif'],
        mono: ['"JetBrains Mono Variable"', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
      },
      backgroundImage: {
        'app-shell': 'linear-gradient(135deg, var(--gray-100) 0%, #e6f0ff 100%)',
        'gradient-primary': 'linear-gradient(135deg, var(--accent-from, #6d28d9) 0%, var(--accent-to, #c026d3) 100%)',
        'gradient-accent': 'linear-gradient(135deg, #0d9488 0%, #7c3aed 100%)',
        // Rich multi-stop gradients ported from the legacy app's most
        // colorful surfaces (Generate Orders' panel title bar, its
        // section-header pills) -- reused across the whole app now
        // instead of being one panel's private CSS.
        'gradient-hero': 'linear-gradient(120deg, #4338ca 0%, #6d28d9 35%, #db2777 75%, #ea580c 100%)',
        'gradient-blue': 'linear-gradient(90deg, #6d28d9, #0369a1)',
        'gradient-green': 'linear-gradient(90deg, #047857, #15803d)',
        // Tab slider: a narrow band of neighbouring violet/magenta shades so the slow drift is felt, not seen.
        // Page banners (GradientPanelHeader): same calm violet family as the tab slider -- the old hero
        // gradient swept indigo->pink->ORANGE every 8s, which read as a flash on every tab open.
        'gradient-banner': 'linear-gradient(100deg, #4338ca 0%, #5b3fd6 28%, #6d28d9 52%, #7e2fc4 76%, #5b3fd6 100%)',
        'gradient-tab': 'linear-gradient(100deg, #5b3fd6 0%, #6d28d9 25%, #7e2fc4 50%, #8b32b0 65%, #6d28d9 85%, #5b3fd6 100%)',
        'gradient-teal': 'linear-gradient(90deg, #0f766e, #0e7490)',
        'gradient-indigo': 'linear-gradient(90deg, #4338ca, #7c3aed)',
        'gradient-pink': 'linear-gradient(90deg, #be185d, #a21caf)',
        'gradient-amber': 'linear-gradient(90deg, #b45309, #a16207)',
        'gradient-cta': 'linear-gradient(120deg, #4f46e5, #a21caf, #db2777)',
      },
      boxShadow: {
        soft: '0 4px 24px rgba(30, 41, 59, .08)',
        glow: '0 6px 18px rgba(124,58,237,.35)',
        'glow-lg': '0 8px 22px rgba(124,58,237,.45)',
        card: '0 2px 10px rgba(15, 23, 42, .06)',
        'card-hover': '0 8px 28px rgba(15, 23, 42, .12)',
      },
      keyframes: {
        'fade-in': { from: { opacity: '0', transform: 'translateY(4px)' }, to: { opacity: '1', transform: 'translateY(0)' } },
        'slide-up': { from: { opacity: '0', transform: 'translateY(10px)' }, to: { opacity: '1', transform: 'translateY(0)' } },
        'scale-in': { from: { opacity: '0', transform: 'scale(0.96)' }, to: { opacity: '1', transform: 'scale(1)' } },
        shimmer: { '0%': { backgroundPosition: '-400px 0' }, '100%': { backgroundPosition: '400px 0' } },
        'tab-in': { from: { opacity: '0.4', transform: 'translateY(3px)' }, to: { opacity: '1', transform: 'translateY(0)' } },
        'gradient-shift': { '0%,100%': { backgroundPosition: '0% 50%' }, '50%': { backgroundPosition: '100% 50%' } },
        'banner-flow': { '0%': { backgroundPosition: '0% 50%' }, '100%': { backgroundPosition: '100% 50%' } },
        'tab-flow': { '0%': { backgroundPosition: '0% 50%' }, '100%': { backgroundPosition: '100% 50%' } },
        float: { '0%,100%': { transform: 'translateY(0)' }, '50%': { transform: 'translateY(-4px)' } },
        'pulse-ring': { '0%': { boxShadow: '0 0 0 0 rgba(124,58,237,.45)' }, '100%': { boxShadow: '0 0 0 12px rgba(124,58,237,0)' } },
      },
      animation: {
        'fade-in': 'fade-in 0.25s ease-out',
        'slide-up': 'slide-up 0.35s cubic-bezier(0.16, 1, 0.3, 1)',
        'scale-in': 'scale-in 0.2s cubic-bezier(0.16, 1, 0.3, 1)',
        'tab-in': 'tab-in 0.3s cubic-bezier(0.22, 1, 0.36, 1)',
        // Kept but opt-in & finite (used for "live" dots / skeletons only):
        shimmer: 'shimmer 1.6s linear 4',
        'pulse-ring': 'pulse-ring 1.6s ease-out 3',
      },
    },
  },
  plugins: [require('tailwindcss-animate'), themePlugin],
} satisfies Config
