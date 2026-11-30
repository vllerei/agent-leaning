import type { Config } from "tailwindcss";

/** 状态色来自 frontend-spec §15.1，颜色名与语义一一对应。 */
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        idle: "#64748b",
        running: "#2563eb",
        ok: "#16a34a",
        error: "#dc2626",
        skipped: "#94a3b8",
        retrying: "#d97706",
        mock: "#7c3aed",
        real: "#0f766e",
        // Design refresh: shared surface/ink/brand tokens for the new shell.
        ink: "#0f172a",
        muted: "#64748b",
        faint: "#94a3b8",
        line: "#e3e9f2",
        surface: "#f7f9fd",
        brand: {
          DEFAULT: "#3b6ef6",
          ink: "#1d4ed8",
          soft: "#eef4ff",
          line: "#bfd0f5",
        },
      },
      boxShadow: {
        float: "0 18px 40px -30px rgba(15,23,42,.55)",
        card: "0 10px 26px -24px rgba(15,23,42,.5)",
      },
      spacing: {
        topbar: "56px",
        palette: "240px",
        workbench: "278px",
        console: "392px",
        inspector: "360px",
        timeline: "200px",
      },
      screens: {
        desktop: "1280px",
      },
    },
  },
  plugins: [],
};

export default config;