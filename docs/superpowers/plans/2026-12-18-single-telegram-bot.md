# Single Telegram bot implementation plan

> **For agentic workers:** Use superpowers:executing-plans or superpowers:subagent-driven-development, with test-driven development.

**Goal:** Operate customer and provider flows through @pomich_help_bot.
**Architecture:** Opt-in single physical transport, independent verified account permissions, one webhook, explicit UX role. Use rollback-compatible configuration.
**Tech Stack:** Python/FastAPI, TypeScript/React, Telegram Bot API.
**Spec:** docs/superpowers/specs/2026-12-18-single-telegram-bot.md

- [ ] Add failing tests for one-token registry, role-neutral identity, private messages, protected legacy webhook, and OTP provenance.
- [ ] Implement single bot config, trusted routing and safe reuse of existing identities.
- [ ] Route frontend links and server-rendered links to the retained bot only when mode is active.
- [ ] Verify backend, frontend, and build; document staging cutover and rollback. No production changes.
