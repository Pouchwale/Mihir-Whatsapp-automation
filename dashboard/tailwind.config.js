/** @type {import('tailwindcss').Config} */

// PouchWale theme. The four brand colours (yellow, pink, blue, orange) plus ink and white come from
// the PouchWale design system; the in-between shades are mixed from those tokens so every existing
// `bg-*-50 … text-*-900` class in the dashboard keeps working and simply turns PouchWale.
//
// Tailwind's own palettes are REPLACED, not extended, so a page can never fall back to the old
// teal / slate look:
//   brand, violet, indigo -> pink      (primary actions, "agent" / "ask item" tags)
//   sky, blue             -> blue
//   amber, yellow         -> yellow    (warnings, highlights)
//   rose, red             -> orange    (errors)
//   slate, gray           -> ink greys (text, dividers; white is the only true neutral)
//   emerald, green        -> kept green on purpose: "healthy / live / delivered" must not be
//                            confused with any brand colour in an operations screen.

const pink = {
  50: "#FFF1F6", 100: "#FFE0EC", 200: "#FFB5D1", 300: "#FF8DB5", 400: "#FE6A9E",
  500: "#FE4587", 600: "#FE4587", 700: "#D52A6C", 800: "#A81E53", 900: "#7A163C",
};
const blue = {
  50: "#EEF8FD", 100: "#D6EFFA", 200: "#9CD9EE", 300: "#6CC6EA", 400: "#3BB1E2",
  500: "#149EDA", 600: "#0E7BAB", 700: "#0B6690", 800: "#0A5274", 900: "#083F59",
};
const yellow = {
  50: "#FFFBE0", 100: "#FAF1A6", 200: "#F7EA73", 300: "#F3E33F", 400: "#E8D734",
  500: "#D9C92A", 600: "#946F00", 700: "#7A5C00", 800: "#5E4700", 900: "#3F3000",
};
const orange = {
  50: "#FFF2EC", 100: "#FFE1D4", 200: "#FFB59A", 300: "#FF8C64", 400: "#FF6E3E",
  500: "#FF561D", 600: "#DB3E0B", 700: "#B23208", 800: "#8A2706", 900: "#5E1B04",
};
const ink = {
  50: "#F7F7F5", 100: "#EFEFEC", 200: "#E2E2DE", 300: "#C9C9C4", 400: "#9A9A95",
  500: "#6B6B67", 600: "#4A4A4A", 700: "#333333", 800: "#1E1E1E", 900: "#111111",
};
const green = {
  50: "#ECFDF5", 100: "#D1FAE5", 200: "#A7F3D0", 300: "#6EE7B7", 400: "#34D399",
  500: "#10B981", 600: "#059669", 700: "#047857", 800: "#065F46", 900: "#064E3B",
};

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    colors: {
      transparent: "transparent",
      current: "currentColor",
      white: "#FFFFFF",
      black: "#111111",
      ink: "#111111",
      brand: pink, pink, violet: pink, indigo: pink, purple: pink,
      sky: blue, blue, cyan: blue,
      amber: yellow, yellow,
      rose: orange, red: orange, orange,
      slate: ink, gray: ink, neutral: ink, zinc: ink,
      emerald: green, green, teal: green,
      canvas: "#FFFFFF",
      pw: {
        yellow: "#F3E33F", pink: "#FE4587", blue: "#149EDA", orange: "#FF561D", ink: "#111111",
        "yellow-tint": "#FAF1A6", "yellow-shade": "#D9C92A",
        "pink-tint": "#FFB5D1", "pink-shade": "#D52A6C",
        "blue-tint": "#9CD9EE", "blue-shade": "#0E7BAB",
        "orange-tint": "#FFB59A", "orange-shade": "#DB3E0B",
      },
    },
    extend: {
      fontFamily: {
        sans: ["Mulish", "Inter", "system-ui", "sans-serif"],
        display: ["Mada", "Archivo Black", "system-ui", "sans-serif"],
      },
      boxShadow: {
        // hard offsets, never blurred (PouchWale: --pw-shadow-*)
        card: "4px 4px 0 0 #111111",
        sm: "2px 2px 0 0 #111111",
        DEFAULT: "2px 2px 0 0 #111111",
        md: "4px 4px 0 0 #111111",
        lg: "6px 6px 0 0 #111111",
        xl: "8px 8px 0 0 #111111",
        pop: "6px 6px 0 0 #FE4587",
      },
    },
  },
  plugins: [],
};
