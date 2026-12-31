/** The colours are defined in src/index.css, once for light and once for dark. */
const names = [
  'page', 'card', 'soft', 'line', 'ink', 'muted',
  'brand', 'brand-dark', 'brand-soft', 'on-brand', 'gold',
  'warn', 'warn-soft', 'bad', 'bad-soft',
]

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      fontFamily: { sans: ['Inter', '"Noto Nastaliq Urdu"', 'system-ui', '-apple-system', 'sans-serif'] },
      colors: Object.fromEntries(names.map((name) => [name, `var(--${name})`])),
    },
  },
  plugins: [],
}
