module.exports = {
  content: ['./index.html', './*.tsx', './components/**/*.tsx', './pages/**/*.tsx', './lib/**/*.tsx'],
  darkMode: 'class',
  theme: {
    extend: {
      fontFamily: {
        sans: ['Space Grotesk', 'sans-serif'],
        mono: ['IBM Plex Mono', 'monospace'],
      },
      colors: {
        gray: {
          50: '#f7f5f1',
          100: '#efe9df',
          200: '#e1d7c9',
          300: '#cbbba7',
          400: '#a9947c',
          500: '#7f6d5a',
          600: '#655748',
          700: '#4f4337',
          800: '#362f27',
          900: '#241f1a'
        },
        primary: {
          DEFAULT: '#1f4d4a',
          50: '#e4f1ef',
          100: '#cfe6e3',
          900: '#1f4d4a'
        }
      }
    },
  },
};
