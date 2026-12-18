---
name: project-seo
description: Review technical SEO for POMICH when auditing crawlability, canonical URLs, metadata or sitemap changes.
---

Use the [claude-seo technical audit](https://github.com/AgriciDaniel/claude-seo/blob/main/skills/seo-technical/SKILL.md) as the reference checklist.

Check the home page, the partner entry and each public landing URL from the sitemap. Inspect initial HTML and rendered metadata separately for this Vite app. Confirm the canonical, title, language and H1 for each distinct landing page. Evaluate robots.txt for Googlebot, GPTBot, Google-Extended, ClaudeBot and PerplexityBot on public pages, assets and excluded API/admin paths using synthetic URLs. Compare service-area claims in structured data with visible service coverage.

Report the URL or repository path, expected and observed behavior, and a reproducible check for each finding. Identify the tested revision and distinguish source checks from live HTTP observations. Record inaccessible pages as unverified. Check only public pages and use no production credentials.
