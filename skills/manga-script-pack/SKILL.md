---
name: manga-script-pack
description: Turn a Japanese manga scenario into the master JSON contract of Manga Gitflow, or revise an existing pack while preserving IDs and limiting affected build stages. Use for script pack authoring, dialogue translation, camera and layout decisions in this repository.
---

Create a complete, validated source pack for the Manga Gitflow builder. The source controls meaning and direction; ComfyUI only creates artwork.

Read the repository's `schemas/master.schema.json` and `examples/master.json` before authoring. When invoked from an installed copy, locate the Manga Gitflow repository from the task context. Keep the user's scenario and characters; resolve routine camera and composition decisions without asking for every shot.

Write the pack to `master/script.json` or the user-specified source path. Use `schema_version: "1.0"`, stable unique IDs for scenes, pages, panels and dialogue, and normalized 0–1 rectangles. Templates require the exact slot count in `shared/model.mjs`; use `custom` for rectangular alternatives. Flag unusual human layout decisions with `manual_override: true` rather than inventing freeform AI geometry.

Populate each panel's visual character, shot, pose, expression, prompt, seed, model and dimensions; line width; SAM target/invert/feather; character placement; background; effects; and dialogue/balloon data. The character prompt should include identity and pose, and exclude text, balloons, borders and baked backgrounds. `workflow_default` preserves the configured workflow model. Choose image dimensions divisible by 16 for FLUX.2.

Dialogue stays text in the source. Preserve intentional Japanese line breaks and use `｜漢字《かな》` for ruby when requested. Put translations under `locales.en[dialogue_id]` (or the requested language code), with natural phrasing; never invent untranslated dialogue. English renders horizontally. Keep Japanese text as the authoritative source.

On revision, preserve IDs, seeds and the `asset` records of unchanged cuts. Do not remove `source: manual` or unlock existing assets unless requested. Change dialogue for wording changes, layout for crop/position changes, and line for line weight changes; do not rewrite visual prompts without a visual change.

Run `python build.py PATH --validate`, then `python build.py PATH --mock --output build/author-preview` for a new pack. The mock planner must leave the source byte-for-byte intact. Deliver the pack path and preview path, and state any deliberate creative assumptions briefly. Real-model execution uses configured workflows and endpoints; authoring a pack does not authorize provisioning a paid RunPod instance.
