import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // For the hosted image only (Dockerfile): the server with just the packages it uses. Not always
  // on, because it makes symbolic links, which Windows refuses without developer mode.
  output: process.env.NEXT_STANDALONE ? "standalone" : undefined,
  cacheComponents: true,
  partialPrefetching: true,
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
