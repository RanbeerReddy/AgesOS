/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#0d0f12",
        panel: "#14171c",
        elevated: "#1b1f26",
        border: "#252a33",
        accent: "#10b981",
        "accent-muted": "#065f46",
        foreground: "#e5e7eb",
        muted: "#9ca3af",
      },
      fontFamily: {
        sans: ["Inter", "Segoe UI", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "Cascadia Code", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
