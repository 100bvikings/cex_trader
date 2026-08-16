module.exports = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        bn: {
          bg: "#0b0e11",
          panel: "#1e2329",
          border: "#2b3139",
          text: "#eaecef",
          muted: "#848e9c",
          yellow: "#f0b90b",
          green: "#0ecb81",
          red: "#f6465d",
        },
        level: {
          s: "#f0b90b",
          a: "#f6465d",
          b: "#f97316",
          c: "#848e9c",
        },
      },
      fontFamily: {
        mono: ["JetBrains Mono", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};
