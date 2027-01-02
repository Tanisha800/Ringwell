import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Stops Next.js from writing instruction files for coding tools into the project.
  agentRules: false,
  experimental: { agentUpgrade: false },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
