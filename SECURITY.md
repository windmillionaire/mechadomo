# Security Policy

## Supported Versions

Security fixes are applied to the latest commit on `main`. Operators should update to the latest version before reporting an issue.

## Trust Boundaries & Threat Model

Personal Toolbox is designed for private, allowlisted individual and household self-hosting — not multi-tenant untrusted SaaS. Operators should understand four key trust boundaries:

1. **Docker Sandbox Egress (`TOOLBOX_SANDBOX_EGRESS=open` vs `restricted`):**
   - By default (`open`), agent containers attach to `study_sandbox_net`, where `host/setup-firewall.sh` (installed root-owned to `/usr/local/sbin/toolbox-sandbox-firewall`) blocks RFC1918, CGNAT, loopback, link-local/cloud metadata (`169.254.0.0/16`), IPv6 local ranges, and host-bridge services while permitting public internet access (needed for web search/research in apps like Study Studio and Travel Planner). Because `agy` runs unattended with `--dangerously-skip-permissions` and mounted credentials, prompt injection from untrusted inputs could exfiltrate workspace files over open egress.
   - For sensitive financial or health apps, set `TOOLBOX_SANDBOX_EGRESS=restricted` in `.env` (after running `sudo ops/generated/apply-host.sh`). Restricted containers attach to the `--internal` `study_sandbox_restricted_net` bridge (zero direct internet/DNS) and route exclusively through `toolbox_core.egress_proxy`, which permits HTTPS `CONNECT` tunnels only to allowlisted Google AI / Antigravity endpoints resolving to public IPs.
2. **Host `docker` Group Privilege:**
   - App services invoke `docker run` to launch agent containers. Standard Linux `docker` group membership is root-equivalent; run Toolbox on a dedicated VM/host (or rootless Docker) and restrict shell/account access accordingly.
3. **Cloud AI Data Flow:**
   - AI chat, structured extraction, audio coaching, and image/PDF autofill send prompts (and consented uploaded media) to Google's Gemini / Antigravity APIs. Digital lab/brokerage PDFs are locally regex-scrubbed for common IDs (SSN, phone, email, MRN, DOB, account numbers) before extraction; raw screenshots and scanned PDFs require explicit user consent (`allow_raw_image=true`) and are not pixel-redacted locally.
4. **Shared Devices & Offline PWA Caches:**
   - Always use Sign Out on shared family devices to clear IndexedDB offline queues and cached API responses (`purgeOnSignOut`).

## Reporting a Vulnerability

Do not disclose suspected vulnerabilities in a public issue, discussion, or pull request. Use GitHub's
[private vulnerability reporting](https://github.com/windmillionaire/toolbox/security/advisories/new).

Include the affected app or component, commit SHA, likely impact, reproduction steps, relevant non-secret configuration, and a sanitized proof of concept when practical. Do not include credentials, API keys, private user data, or access to a live installation.

Reports are handled on a best-effort basis. The maintainer will generally acknowledge a report within seven days, investigate it, and coordinate public disclosure after a fix is available. This project does not offer a bug bounty.

Only test systems and data you own or are explicitly authorized to test. Ordinary bugs and feature requests can use public GitHub issues.
