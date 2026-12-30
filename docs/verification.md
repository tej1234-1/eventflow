# Verification — v0.1

- 26 automated Python tests passed with temporary SQLite (one upstream Starlette TestClient deprecation warning).
- Next.js TypeScript check and production static export completed successfully.
- Real HTTP smoke test against Uvicorn: health and static assets, registration and secure cookie shape, queued order processing and conditional result with five checkpoints, stats, webhook idempotency, logout.
- Browser automation could not run in the build environment. On the user’s Windows computer the login screen, workspace registration, and first order-routing workflow succeeded; the five steps and final priority route were verified from the screenshot. Broader mobile and editor interaction testing is still pending.
- Docker build, PostgreSQL parallel execution, and cloud deployment are not yet independently verified. The GitHub Actions PostgreSQL job exercises concurrent enqueue/claim/checkpoint and schema qualification.
