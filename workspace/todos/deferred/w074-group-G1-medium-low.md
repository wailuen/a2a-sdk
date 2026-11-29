# w074 — unit:G1 deferred medium/low findings

> **Status 2026-11-29: every entry below was fixed in the post-wave fix rounds (fix agent, then a fresh redteam and a hand-fix round). Kept for history only; nothing here is open. Do not file or redo these.**


- Wave: w074
- Scope: unit:G1
- Date: 2026-11-29

Non-blocking — these did not block w074's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — docs/protocols.md:239

Quote: "  `isError` (`The user's answer cannot be returned for this tool.`): its"

The AC (e) rewrite replaced only the words starting at "`outputSchema`" and left the old lead-in "its" at the end of line 239. The rendered sentence now reads "...for this tool.`): its it declares `emits`, so its result must be typed `structuredContent`...", which is garbled. The new line 240 also runs past the paragraph's ~80-column wrap.

Fix: Delete the trailing "its" on line 239 so the sentence reads "...for this tool.`): it declares `emits`, so its result must be typed `structuredContent`, and user-typed content". Then re-wrap lines 239-241 to the paragraph's width. Keep the AC (e) phrase word for word.

Codify: A partial-phrase doc replacement must re-read the whole joined sentence across line breaks; a leftover lead-in word from the old phrase garbles the new one.

SDK candidate: yes

## RT-002 (low) — agent_sdk/routes/mcp.py:181

Quote: "# No resume_handler on a tool that declares `emits`: the tool declares"

The AC (i) comment rewrite gives a comma splice that says the same thing twice: "on a tool that declares `emits`: the tool declares emits, so its result must carry typed structuredContent in both output-schema modes, a success without it would break...". The third line (183) was not re-wrapped like the lines around it.

Fix: Keep the AC (i) phrase and rewrite the lead-in, for example: "# No resume_handler on an `emits` tool: the tool declares emits, so its result must carry typed structuredContent in both output-schema modes; a success without it would break MCP structured output, and user-typed content must never become typed output." Wrap it to match the lines around it.

SDK candidate: yes
