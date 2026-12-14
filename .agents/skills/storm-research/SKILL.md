---
name: storm-research
description: STORM research method (Stanford) — multi-perspective research that generates 5 expert personas, fans out their questions, retrieves answers with sources, and synthesizes a Wikipedia-quality outline/article. Use when the user asks for STORM research, deep/thorough research on a topic, a research report, a long-form article draft (2,000+ words), or multi-perspective analysis. Not for quick factual lookups or short-form content — the overhead isn't justified there.
---

# STORM Research Method

STORM = **S**ynthesis of **T**opic **O**utlines through **R**etrieval and **M**ulti-perspective questioning (Stanford OVAL, github.com/stanford-oval/storm). Produce comprehensive, balanced research by surfacing the full question space through distinct expert perspectives *before* researching answers, then synthesizing into a structured outline or article.

Official pipeline: **Knowledge Curation → Outline Generation → Article Generation → Article Polishing**, mapped to the phases below.

**Critical rule: maintain strict phase separation.** Never collapse the phases into a single mega-prompt — enumerating questions before researching answers is the point of the method. Complete each phase before starting the next.

## Phase 1 — Perspective Discovery

**Survey first, then generate.** Per the official method, discover perspectives by surveying existing articles on *similar topics* (search for overview articles, Wikipedia pages, and surveys of neighboring topics; note what angles their sections cover). Derive the perspective set from that survey rather than inventing it cold.

Then shape the discovered angles into **5 distinct expert personas**. Each persona must include:
- Professional role
- Domain background
- Specific stake in the topic
- Evaluation lens (what they judge quality/truth by)

Use these five archetypes as a coverage check on the surveyed angles (adapt titles to the topic):
1. **Domain Expert** — accuracy, nuance, edge cases from the technical/specialist viewpoint
2. **Practitioner** — real-world workflow friction, adoption challenges, day-to-day realities
3. **Skeptic** — counterarguments, failure cases; prevents one-sided output
4. **Newcomer** — foundational definitions and common misconceptions experts overlook
5. **Adjacent Expert** — cross-disciplinary connections and analogies from a neighboring field

Diversity requirement: personas must not sound alike; the Skeptic and Newcomer are mandatory and may not be softened or merged.

**Boardroom mode (decision-grade research):** when the research supports a real decision (invest/build/buy, strategy, architecture choice), scale to **10 decision-relevant perspectives** instead of 5 generic ones — derive them from who actually has a stake in the decision (e.g. customer, operator, competitor, regulator, financier, integrator), keeping the Skeptic and Newcomer.

## Phase 2 — Multi-Perspective Questioning

- Each persona generates **5–8 questions** in their own voice/lens (25–40 raw questions).
- Deduplicate across personas → typically **20–30 unique questions**.
- Enumerate ALL questions before researching ANY answer. Do not answer as you go.
- Show the deduplicated question list grouped by persona before moving on.

## Phase 3 — Research and Retrieval (Knowledge Curation)

Run this as **simulated conversations** — the official STORM mechanism: for each persona, simulate a multi-turn dialogue between that persona (as interviewer) and a topic expert whose every answer must be grounded in retrieved sources (WebSearch/WebFetch, local documents). After each grounded answer, the persona updates its understanding and may ask follow-up questions in its lens — up to 2–3 turns of follow-ups per thread, stopping when answers stop adding new information. Prefer retrieval over recall for anything dated, quantitative, or contested.
- Store each result as a **question → answer → source** triple; keep source attribution for every claim used later.
- Fan out: batch independent searches in parallel; for large question sets, delegate persona-sized batches to subagents (one agent per persona works well).
- Maintain a **contradiction ledger** as you go: every time two sources or two personas' findings disagree, log the claim, both sides, and their sources. Do not resolve entries silently.
- Mark unanswered/weakly-sourced questions explicitly rather than silently dropping them.

## Phase 4 — Outline Synthesis and Writing

1. Cluster the Q&A pairs into logical themes.
2. Arrange themes into a coherent **source-mapped H2/H3 outline** — each outline node lists which Q&A triples (and therefore which sources) feed it. Keep a lightweight **mind map** view: topic → themes → claims, so the conceptual structure stays visible as it evolves.
3. **Surface conflicts explicitly** — render the contradiction ledger into the outline where each conflict belongs; present the tension, never smooth it over.
4. Identify gaps (questions with no good answer) and list them in an "Open questions" section.
5. **Moderator pass (Co-STORM):** step back as a neutral moderator and generate thought-provoking questions from **retrieved-but-unused information** — sources found during Phase 3 that no persona's answer drew on. Also ask: what insight is implied across personas but claimed by none? Research and add the resulting nodes to the outline.
6. **Draft only after the outline stabilizes** — if step 5 changed the outline materially, repeat it once; then, if the user wants full content (not just the outline), expand section by section, carrying the source citations through.

## Phase 5 — Article Polishing

When producing a full article (not just an outline):
- Add a lead section summarizing the whole piece (Wikipedia-style).
- Remove duplicate or overlapping content across sections.
- Verify every load-bearing claim still has its citation attached; fix orphaned claims.
- Final read for balance: does any perspective dominate beyond what sources justify?

## Parameters and scope

- Best for long-form output (2,000+ words) and decision-grade research; skip STORM for quick lookups.
- Question volume: 5–8 per persona, deduplicated.
- Keep phases visible to the user: post the personas, then the question list, then research progress, then the outline.
- Cite sources in the final deliverable (markdown links).
