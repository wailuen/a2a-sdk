---
id: LRN-617
title: Byte-identical AC tested with field spot-checks
category: testing
severity: high
source: redteam
date: 2026-12-01
---

## What happened
The GH-298 AC says an agent with no visibility set yields a card byte-identical to v0.31.0. `test_no_visibility_card_unchanged` only checked `a2ui_enabled`, the catalog list and one output mode, so reordering catalogs or dropping Tier 2 emitters would still pass.

## Root cause
The test spot-checked a few fields instead of comparing serialized output to a reference.

## Check
In `tests/test_gh298_card_app_only_emits.py`, confirm the test builds a reference card the old way and asserts `json.dumps(card, separators=(',',':')) == json.dumps(ref, separators=(',',':'))`, with a Tier 2 emitter in the toolset.

## Prevention
When an AC says "byte-identical" or "unchanged", plan a test that serializes the whole output and compares it to a reference built with the pre-change code path.
