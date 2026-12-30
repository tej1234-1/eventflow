import type { NextConfig } from "next";
const config: NextConfig = { output: "export", trailingSlash: true, images: { unoptimized: true }, cacheComponents: false, partialPrefetching: false };
export default config;
