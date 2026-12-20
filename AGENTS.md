# Project Instructions
- Always read `.kiro/steering/product.md`, `.kiro/steering/structure.md`, and `.kiro/steering/tech.md` before making changes.
- For the `smart-plug-web-monitor` feature, strictly follow `.kiro/specs/smart-plug-web-monitor/requirements.md`, `design.md`, and `tasks.md`.
- Execute only ONE task at a time from `tasks.md`, run its verification/tests, and mark it `[x]` in `tasks.md` when done.
- Target deployment is Armbian STB (aarch64, 1.87 GiB RAM). Keep container memory limits to `128m` and store persistent volumes on `/mnt/nas`.
