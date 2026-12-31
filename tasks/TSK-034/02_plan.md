# TSK-034 — Plan
For researchers comparing actual campaign manifests, show task overlap, quality and price coverage in Deep analytics. Use existing ink #192238, iris #6955d8, sea #126959, paper #ffffff and lavender #eeeafb with Bricolage Grotesque, Manrope and IBM Plex Mono. Compare with paired bars and exact values. Prefer a task overlap view over a row of summary cards. Disclose missing prices and unequal attempts.

    Campaign A | Campaign B
    Scope      | Task overlap
    Metric     | A and B bars | Exact values

Modify README.md, dashboard/src/{main.tsx,lib/analytics.ts,components/HeroStats.tsx,components/workspace/Overview.tsx,components/workspace/Analytics.tsx}, dashboard/tests/audit-v2-stats.test.cjs, docs/{images/screenshot.jpg,log.md,index.md,concepts/frontend-workspace.md}. Add dashboard/src/{components/workspace/CampaignComparison.tsx,lib/campaignComparison.ts,campaigns.css}, dashboard/tests/campaign-comparison.test.cjs, docs/concepts/neon-high-review.md and tasks/TSK-034/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. No deletions.

| Goal | Required result | Check via scripts/filter_output.py |
| --- | --- | --- |
| Campaign and labels | Direction, filters and missing prices pass | npm --prefix dashboard test and python -m pytest tests/unit/test_headline_consistency.py |
| Layout | Mobile and desktop controls work | node temporary Chrome check and npm run build, lint, format:check, typecheck in dashboard |
| Evidence | Account for all 20 records, distinguish inference and direct evidence | python temporary evidence check |
| Docs | Reconcile README and unchanged snapshot | python temporary README check, python scripts/lint_frontmatter.py and git diff --exit-code origin/main -- dashboard/public/data.json |

Reviewed and approved against the requested scope. Merge after passing CI.
