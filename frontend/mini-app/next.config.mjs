/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "export",
  basePath: "/mini-app",
  trailingSlash: true,
  images: { unoptimized: true },
  poweredByHeader: false,
  env: { NEXT_PUBLIC_ROXY_E2E: process.env.ROXY_E2E === "1" ? "1" : "0" },
};

export default nextConfig;
