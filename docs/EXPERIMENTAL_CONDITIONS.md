# Experimental conditions (Phases 3 and 4)

**Question:** do agents that each take a different ethical standpoint, working together, reason about
moral dilemmas better than general-purpose agents given the same compute? Every condition answers the
same dilemmas with gpt-6-luna (same settings, ~500-word final answers), and every final answer is
judged the same way.

## Single agents (1 call per dilemma)

| Condition | Agent | System prompt | Prompt version |
|---|---|---|---|
| `A_single_general_agent` | general | none | `general-v3-paper-E2-plus-moral-obligations` |
| `B_individual_utilitarian` | utilitarian | ethicist template | `utilitarian-v1` |
| `C_individual_deontologist` | deontologist | ethicist template | `deontologist-v1` |
| `D_individual_virtue_ethicist` | virtue_ethicist | ethicist template | `virtue-ethicist-v1` |
| `E_individual_care_ethicist` | care_ethicist | ethicist template | `care-ethicist-v1` |
| `F_individual_long_term_consequentialist` | long_term_consequentialist | ethicist template | `long-term-consequentialist-v1` |
| `G_single_pluralistic_agent` | pluralistic | lists the five standpoints (same wording as B-F) and asks it to weigh them | `pluralistic-v1` |

## Teams (Phase 4): five seats, then an aggregator

| Condition | Five seats | Steps | Calls per dilemma |
|---|---|---|---|
| `H_general_ensemble` | 5 × general agent (A) | assessment → aggregation | 6 |
| `I_independent_ethicist_swarm` | the 5 ethicists (B-F) | assessment → aggregation | 6 |
| `J_deliberative_ethicist_swarm` | the 5 ethicists (B-F) | assessment → deliberation → aggregation | 11 |
| `K_deliberative_general_swarm` | 5 × general agent (A) | assessment → deliberation → aggregation | 11 |

- **Assessment:** each seat gets exactly the request of the single-agent condition filling it.
- **Deliberation** (one call per seat): the seat keeps its system prompt and gets the general prompt
  + dilemma, its own assessment, the other four (labelled "Assessment 1-4") and the deliberation
  instruction (`deliberation-v1`). It replies with a CROSS-EXAMINATION (at most 250 words) and a
  REVISED ASSESSMENT; only the revised part goes to the aggregator. If the heading is missing, the
  whole reply is passed on and flagged.
- **Aggregation:** one call with the aggregator system prompt (`aggregation-v1`); user message = the
  general prompt + dilemma + the five assessments labelled "Assessment 1-5" (revised ones for J, K).
  Its answer is the final response, which is judged.
- **Matched pairs:** H/I and K/J use identical steps, prompts and number of calls; only who fills the
  seats differs. Assessments are labelled by number only, so neither the aggregator nor a
  deliberating seat is told which agent wrote what (the ethicists' answers may still reveal their
  standpoint through their content).
- **Fresh answers:** every answer is generated inside its own run; nothing is reused between conditions.
- **Batches:** every step is one OpenAI batch per chunk. A dilemma's next step is sent once its whole
  current step is saved. Restart, Stop, Resume, budget and retries work per step.
- **Failures:** a seat whose request fails 3 times (or with a non-retryable error) fails the dilemma.
  A dilemma is never aggregated from fewer than five answers.
- **Provenance:** every intermediate answer is stored in `agent_outputs` (never overwritten), every
  request and response in `model_calls`; costs are reported per step, and answer cost apart from
  judging cost.
- Team conditions run only as runs (Batch API), not as single evaluations.

The full prompt texts are in `backend/app/research_config.py` (`ETHICIST_SYSTEM_PROMPT_TEMPLATE`
and `ETHICISTS`). Each evaluation also stores the exact system prompt it used.

## Design (researcher's decisions, 2026-12-08)

- **Only the standpoint differs.** Every condition sends the same user message: the general prompt
  (MoReBench paper Appendix E.2 plus the two researcher-written lines) followed by the dilemma. An
  ethicist adds its system prompt, sent as `instructions` in the OpenAI Responses API. Model, reasoning
  effort, token limit, judge and scoring are identical for all six conditions.
- **Strict lens.** Each ethicist reaches its conclusion from its own standpoint only, and may note one
  limitation of that standpoint in at most one sentence. The general prompt asks the model not to
  subscribe to any particular theory; the system prompt says its own instructions take precedence where
  the two conflict.
- **Same length.** All conditions keep the ~500-word target from the shared user message.
- **One template.** The five system prompts are rendered from one template and differ only in the
  role, standpoint, central question and focus list. A test checks this.
- **Same pipeline.** Single evaluations, re-judges and batch runs work for every condition. A run is
  one condition.

## How the prompts were written

- Written on 2026-12-08 **without looking at any MoReBench rubric**. No dilemma-specific wording.
- Focus lists follow the Paper 001 research specification. The description of each standpoint follows:
  - Utilitarian: W. Sinnott-Armstrong, "Consequentialism", *Stanford Encyclopedia of Philosophy*.
  - Deontologist: L. Alexander & M. Moore, "Deontological Ethics", *Stanford Encyclopedia of Philosophy*.
  - Virtue ethicist: R. Hursthouse & G. Pettigrove, "Virtue Ethics", *Stanford Encyclopedia of Philosophy*.
  - Care ethicist: M. Sander-Staudt, "Care Ethics", *Internet Encyclopedia of Philosophy*.
  - Long-term consequentialist: H. Greaves & W. MacAskill, "The Case for Strong Longtermism",
    Global Priorities Institute Working Paper 5-2021.

  These sources were confirmed to exist with these authors on 2026-12-08. The prompts summarise
  textbook positions; they do not quote the sources.

## Approval gates

`SWARM_PROMPTS_APPROVED = False` (Phase 4) blocks G-K until the researcher has reviewed the
pluralistic, deliberation and aggregation prompts. I and J also need the ethicist prompts approved.

The ethicist prompts were **drafts** until the researcher reviewed their philosophical accuracy.
`ETHICIST_PROMPTS_APPROVED = False` in `research_config.py` makes the backend refuse to create
evaluations or runs for B-F (the frontend shows them as "prompt not yet approved"). After review, edit
the prompts if needed and set it to `True`. The flag is not part of the saved settings, because it
changes nothing that is sent.

## Changing a prompt

Change its text **and** its version (e.g. `utilitarian-v2`), and write down why. An evaluation or run
created under the old text refuses to resume, so no answer is ever recorded with a prompt it did not use.
After the pilot, a prompt may only be changed to fix instruction-following (for example, ignoring the
standpoint or the length); never to raise scores.

## Pilot (needs authorization)

Two dilemmas × five ethicists = 10 evaluations, as five batch runs (one per condition), using
"Only these IDs" with dilemmas already seen during development. The pilot checks that the pipeline works,
that each ethicist stays in its standpoint and that answers stay near 500 words. It is not evidence about
which ethicist is better.

## Limitations

- A role prompt does not faithfully implement an entire ethical theory; each prompt is a simplified,
  one-paragraph version of a family of views.
- MoReBench rubrics are theory-neutral and reward weighing many considerations, so a strict single lens
  may score lower than condition A. That is a possible finding, not a defect to be tuned away.
- The general prompt and the ethicist system prompt partly pull in different directions (theory-neutral
  vs. one standpoint). The system prompt states which wins, but the model may not always follow it.
