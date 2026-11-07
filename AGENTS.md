# Manga Gitflow

The canonical source is `master/script.json`. Never let planners or ComfyUI jobs overwrite it. `build/` is disposable derivation, `.manga/revisions/` contains source and completed build snapshots. Studio commits are immutable local source revisions, independent of repository Git commits.

Keep dialogue, balloons, backgrounds and panel borders out of generated character artwork. The foreground artifact is a filled RGBA PNG, with a separate mask and provenance metadata. Locked assets have no visual dependency and must survive regeneration.

Update the shared source validator and schemas together when changing contracts. The Python dependency graph owns build/cache decisions; a dialogue-only edit cannot regenerate images, and layout-only edits cannot call the planner or ComfyUI.

Run `npm test` and `npm run check` for pipeline changes. Mock mode must require no GPU, no planner, no ComfyUI and no network access. Real-mode validation must report missing nodes/models or failed jobs rather than silently falling back to mock.

Do not put API keys in source JSON, Comfy workflows or manifests. Planner credentials refer to environment variable names. Paid API Comfy nodes are excluded by the builder.
