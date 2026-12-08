LuminaReader
============

Chat-first reading workspace with source references, bounded tool execution,
document-isolated answer caches, reusable workflows and persistent usage totals.

This repository contains application code and offline tests. Book texts,
databases, conversation caches, usage ledgers, API credentials and generated
build output are intentionally excluded. A Git checkout does not restore the
private contents of data/ or browser-local discussion history.

Public multi-user service
-------------------------
https://reader.owenw.me is deployed independently on 39.105.35.222 with Nginx,
HTTPS and an unprivileged systemd/Gunicorn service. It uses email-verified
accounts, private user uploads, server-saved discussions and encrypted per-user
model API configuration. OpenAI Responses and Chat Completions adapters cover
OpenAI, Qwen, DeepSeek and administratively approved compatibility endpoints.
The private local novel and local model credentials are not published.
SMTP must be configured before registration opens. See deploy/README.txt for
the restricted configuration file, resource limits, isolation and update steps.

Run the current version
-----------------------
The main local deployment is V1 with the full existing book and the latest
shared evidence-retention, pagination and automatic gap-acquisition fixes.
Open http://127.0.0.1:5173/ (API: 5001). V2 remains an archived pilot; no further
comparisons are scheduled or automatically run.

With dependencies and private model configuration already present:
.venv/bin/python scripts/start_v1.py
This starts detached local API/frontend processes, writes their logs and PIDs
under ignored data/runtime/v1/, and performs read-only health checks. It does
not submit questions, regenerate answers or perform paid preprocessing.

Verified runtime: Python 3.12; Node.js with npm.

1. python3 -m venv .venv
2. .venv/bin/pip install -r requirements.txt
3. npm ci
4. Copy .env.example to .env and configure the model and database location.
   Export OPENAI_API_KEY in the shell running the API, or set
   LUMINA_OPENAI_ENV_FILE to an existing private env file. Never commit a key.
5. .venv/bin/python src/api/app.py
6. In a second terminal: npm run dev -- --host 127.0.0.1
7. Open http://localhost:5173 and load a TXT or Markdown document.

An existing data/reader_novel.db can be reused. Fresh TXT/Markdown imports are
split and indexed locally; import does not automatically launch paid chapter
analysis. Without existing analyzed data, retrieval uses original text.

Model selection remains separate from the harness. The current API adapter
supports OpenAI Responses and an OpenAI-compatible Qwen endpoint. Self-hosted
token usage is shown without inventing a hardware-cost rate.

Verification (no paid model calls)
----------------------------------
.venv/bin/python -m unittest discover -s tests -q
npm run build
git diff --check

Architecture and source entry points
--------------------------------------
docs/reader-architecture.html                 current implementation reference
src/core/pipelines/novel/HARNESS.txt           protocol and default limits
src/api/app.py                               HTTP entry points
src/core/pipelines/novel/chat_runtime.py       jobs, checkpoints and answer cache
src/core/pipelines/novel/reader_harness.py     plan/act/observe loop
src/core/pipelines/novel/reader_tools.py       bounded reading and aggregation
src/core/pipelines/novel/spending.py           persistent accounting
src/core/pipelines/novel/batch.py              optional paid chapter analysis

Current limits
----------------
The chapter analysis stores a short summary, key-event strings and people.
It does not yet provide a verified cross-chapter event graph, narrative-phase
boundaries, causal links, foreshadowing payoffs or character knowledge timelines.
Valid citation IDs do not by themselves prove a claim is entailed by its source.
The next design must preserve these distinctions and the cost controls.

Compact-first V2 design (proposal, not deployed)
-----------------------------------------------
docs/compact-reader-v2.html               offline architecture proposal
docs/compact-reader-v2-contracts.json     proposed evidence/data contracts
docs/compact-reader-v2-policy.json        skills, reading-depth and cost policy
docs/compact-reader-v2-evaluation.json    48 UNEXECUTED coverage cases
docs/compact-reader-v2-validation.txt     actual document verification scope

Rebuild the proposal without model calls:
.venv/bin/python scripts/build_reader_design_specs.py
.venv/bin/python scripts/build_compact_reader_design.py

The runnable baseline is preserved as v1.0.0-reader-baseline. The design does
not initiate paid preprocessing, migrate databases or replace the current chat.

Bounded V2 pilot (separate runtime)
-----------------------------------
The optional V2 runtime indexes original-order chapters 1738-1841 only. It adds
source-linked events, character states, candidate clues, cross-chapter links,
phases, and a model-reviewed fate/rank ledger. These records are not a human
adjudication of all facts and do not constitute a full-book V2 rollout.

The pilot uses an independent database, index, answer cache and spending ledger:
data/version-comparison/v2/. Original V1 data and historical answers are reused
read-only. Preprocessing has a persistent USD10 maximum, shared by physical
retries and resumed work. Unknown request usage retains its reservation.
Chapter complexity changes extraction output allowances; required fields remain.

Prepare the isolated source database without a model call:
.venv/bin/python scripts/run_compact_pilot.py --prepare-only

Run/resume preprocessing under the authorized limit (paid model calls):
.venv/bin/python scripts/run_compact_pilot.py --budget 10

Finish cross-phase storylines and distant clues under that SAME limit:
.venv/bin/python scripts/finalize_compact_pilot.py

Run V2 API on another port while V1 remains on 5001:
LUMINA_READER_VERSION=v2 LUMINA_API_PORT=5002 LUMINA_DB_PATH="$PWD/data/version-comparison/v2/book.db" .venv/bin/python src/api/app.py

Run V2 frontend while V1 remains on 5173:
VITE_API_BASE=http://127.0.0.1:5002/api npm run dev -- --host 127.0.0.1 --port 5174 --strictPort

Open http://127.0.0.1:5174/comparison.html for the local comparison workspace.
The comparison runner waits for index publication and invokes only V2:
.venv/bin/python scripts/compare_reader_versions.py

Each V2 question retains the ordinary bounded harness limits, including its
separate default USD0.50 maximum. The preprocessing authorization does not reset
when a worker resumes. Generated request results and accounting stay in data/.

Comparison provenance matters: four saved cases are historical fixed-evidence
GPT generations, with retrieval already supplied. A fifth narrative recap is a
real prior chat, recovered by reproducing its original cache fingerprint. That
chat used 110 source chapters, while this pilot indexes 104; the page labels the
coverage difference. Historical generation cost, new question cost and one-time
preprocessing cost are separate. Missing latency/usage remains unknown. Scores
must name their source-checked criteria; citation existence is not factual proof.

Measured pilot, 2026-11-19
--------------------------
All 104 chapters were indexed, with 515 events, 82 overlapping phase units,
11 story arcs, 399 event links, source-linked clue candidates and a 40-record
fate/rank ledger. Source reference and graph ID checks pass. These checks do
not prove that every generated interpretation is correct.

Preprocessing returned 2,226,721 known tokens at USD8.834349. Two requests lack
complete usage receipts; their USD0.422265 reservations remain held. Known
cost plus unresolved reservations is USD9.256614, within the original USD10.
One official input-token count allowed a tighter final reservation without
increasing that limit. Retries and resumed work are included.

The five historical V1 generations used 289,044 tokens at USD0.850938; no new
V1 generation was made. V2 used 527,264 tokens at USD1.460031 across 30 physical
model requests. Two jobs resumed saved evidence after a conservative budget
stop; the totals include both attempts. Each stayed below USD0.50. Missing
V1 latency remains unknown, and fixed-evidence V1 timings exclude retrieval.

Agent source review found 21/23 shared key items satisfied by V1 and 18/23 by
V2. This is a targeted check, not independent human grading or book-wide
accuracy. V2 omitted the latter battle/aftermath in the narrative recap and
left some explicitly resolved states unknown. Both versions also overstate
rank precision for some people. V2 found a real conflicting rank description
in a paragraph absent from V1's frozen input; that extra finding is not scored
as an equal-input advantage. These results do not establish a V2 improvement.

The final code derives context metadata locally, retains older original
evidence across the observation window and deduplicates repeated ledgers.
The evidence-window changes passed offline regression checks but were not
paid-retested on these five answers; displayed results remain the actual run.
91 offline tests and the frontend build pass. A real replay of a grounded
partial answer made zero model calls and left the spending ledger unchanged.

The local comparison includes full answers, costs, tokens, latency, original
review excerpts and initial stop/continuation records. Private source text,
answer snapshots and ledgers remain under ignored data/version-comparison/.
To continue only previously budget-stopped V2 jobs after a repair, once:
.venv/bin/python scripts/resume_compact_comparison.py

Harness repair and comparison, 2026-11-25
----------------------------------------
The QA harness now has a separate version (reader-compact-harness-v2.1.1), so
changing its retrieval/runtime does not rebuild the paid preprocessing index.
It expands event links and later entity states, filters aggregate records by
their covered chapters, and includes scope in scope-dependent tool cache keys.
Small source ranges are preloaded. Large reads are projected to paragraph IDs
before context limits; raw proof, canonical fate records and story maps have
separate durable channels. Low-budget delivery uses a counted, bounded final
packet instead of consuming the remaining allowance on another planning loop.

Private per-request inputs, decisions, usage and completed checkpoints are now
retained for replay. Historical answers are archived before each comparison.
The comparison page shows V1, expandable old V2 and repaired V2, plus all stop
and repair records. No previous answer or rubric is fed into new generation.

The same five questions used 543,637 tokens and USD1.454570 across 23 model
requests, including repair attempts. Old V2 used 527,264 tokens, USD1.460031
and 30 requests. Tokens increased 3.1%; cost is essentially unchanged. This run
improves key coverage but does not establish a lower operating cost. All five
questions stayed below their cumulative USD0.50 cap. No new preprocessing or
V1 generation was made.

The source review adds the previously missed explicit departure flight in
chapter 1841, applying the same 24 key checks to all three saved versions:
V1 21/24, old V2 18/24, repaired V2 24/24. These are targeted agent-reviewed
items, not whole-answer or book-wide accuracy. A remaining wording issue is
calling chapter 1739 arrival at the village entrance: it says the car is near
the village; formal entry is in chapter 1744. The old evaluation scope comment
incorrectly implied the departure was outside the pilot; its bounds remain
1738-1841, and the corrected comment is recorded explicitly.

100 offline tests, production build and local browser checks pass. A real
cached replay made zero new model requests and left spending unchanged.
Private results: data/version-comparison/v2/comparison.json and the dated
comparison archives; validation-2026-11-25.json records the measured totals.

Reproduce this round (paid only for missing new V2 results; defaults to the
same per-question cap; prior V1 and V2 answers remain frozen):
.venv/bin/python scripts/recompare_compact_pilot.py

Explicitly repair selected failed cases within their original remaining cap:
.venv/bin/python scripts/repair_compact_comparison.py --cases CASE_ID
Use --resume only to continue a saved budget-stopped repair checkpoint.

Same-harness index ablation, started 2026-12-07
----------------------------------------------
The five existing questions now have a controlled two-arm comparison. Both
arms use reader-compact-harness-v2.2, GPT-6.1 Sol / medium, identical raw
chapters 1738-1841, questions, tool definitions and USD0.50 per-question caps.
The legacy arm copies existing V1 summary/event/person fields into the common
tool schema without adding semantic facts or paragraph citations. It lacks
the rich arc/state/fate/clue indexes. Runtime lexical localization and raw
reading remain available to both arms. Historical V1 answers are untouched.

                     Legacy index      Rich index
Known QA cost        USD0.788751       USD0.874065
Total tokens         284,548           330,265
Model requests       18                16
Elapsed seconds      390.635           245.689
Uncached-rate cost   USD0.704176       USD0.754850
Source checks        15/25             23/25

These are targeted assistant-reviewed coverage checks, including omissions,
not blind or book-wide accuracy. The main 24 checks score 15/24 and 23/24;
the extra source-number inconsistency is missed by both arms. The legacy
arm answers the two small-range questions correctly at lower cost. The rich
arm retrieves the failed breakthrough and bronze-warrior ranks, and its fate
ledger supports the complete nine-person census. This run does not isolate
the cost effectiveness of every preprocessing field, nor establish an optimal
legacy harness: both arms still lose relevant already-read originals during
final context compression. The rich story answer loses both final deaths.

The offline audit identifies specific shared runtime repairs to prioritize:
page large catalogs instead of dropping them; keep a bounded, provenance-led
fact/state memory for raw-reading paths as well as prebuilt fate records;
count real input before forcing an early budget final; preserve requested
story endpoints and outcomes; distinguish unread evidence from missing book
content. No paid repair reruns were made in this experiment.

Total new QA cost is USD1.662816; new preprocessing cost is zero. Historical
V1 preprocessing cost remains unknown. Existing rich preprocessing has known
cost USD8.834349 plus USD0.422265 unresolved reservations, not charged again.
All ten QA runs returned complete usage; every slot stayed within its cap.
The 19 frozen historical answer hashes and all frozen experiment code/source
hashes were verified. Price checks use the official GPT-6.1 Sol model page.

Prepare offline, then explicitly run paid generation for unstarted slots:
.venv/bin/python scripts/compare_index_ablation.py
.venv/bin/python scripts/compare_index_ablation.py --run
Completed AND failed slots are never regenerated; interrupted slots stop for
accounting review. The runner aborts on changed frozen code, model or sources.
Private snapshots, contract, answers, receipts, source review and validation:
data/index-ablation/2026-12-07/
Offline audit (no API): .venv/bin/python scripts/audit_index_ablation.py
Open http://127.0.0.1:5174/ablation.html for paired answers, costs, source
checks and execution/context audits. Earlier comparison archives are retained.

Offline shared-context repair, 2026-12-08
---------------------------------------
reader-compact-harness-v2.3 and reader-tools-v1.1 share bounded verbatim
evidence selection and catalog projection. Bootstrap hints have a small soft
budget; explicitly requested source and claim provenance take precedence.
Generic literal state-change cues rank source passages without deciding facts.
The final packet now keeps the planning evidence window (up to 12,000 source
characters) instead of selecting another 7,000-character subset. Coverage
metadata distinguishes material retrieved but omitted from unread chapters.
Exact input counting precedes a budget fallback; the spending cap is unchanged.

Catalog requests accept the old limit parameter, but actual pages are bounded
by 24 entries and a character limit. next_call carries the unchanged source
range and an offset computed from the actual returned count. One directory
page is reserved in the observation window. Large raw reads show only a ref
preview; complete passage_ids remain in backend results for tool references.
Cache versions change, while historical answers, indexes and receipts remain.

Replay uses the ten existing terminal states, reprojects catalog hints and
builds new context packets. It executes no new read/scan/get_evidence action, model generation,
input-count request or network call. All 80 original experiment files retain
their hashes. New results do NOT replace paid answers or revise their scores.

Previously audited evidence visibility (not answer accuracy):
- Legacy full census: 9 of 11 probe passages had been retrieved. Visibility
  rises from 1 to 9. With the old 7,000-character limit, selection alone keeps
  7; retaining the planning window keeps all 9. The 2 unread final-death
  passages remain absent. Identity paragraphs explicitly requested in the old
  run are preserved alongside the three bell deaths.
- Rich story recap: all 3 probes were retrieved, but only the departure was
  visible. Both final-death passages now remain, restoring visibility to 3/3.
- Legacy story recap: the final-death passages were never retrieved, so this
  replay cannot recover them. The 80-chapter catalog now pages 16 at a time,
  five pages total, without duplicates or omissions. Actual visible directory
  content replaces the old oversized result that was dropped entirely.
- Legacy rank comparison: the audited failed-breakthrough, bronze late-stage
  and conflicting-rank passages were not retrieved; context repair does not
  recover them. The rich rank run already displayed these passages, showing
  that source visibility alone does not guarantee model interpretation.

Offline replay, zero new API expense:
.venv/bin/python scripts/replay_harness_context.py
Private report and context packets:
data/offline-harness-replay/2026-12-08/
The frozen paid runner intentionally rejects changed harness code. A future
paid comparison needs a new experiment contract; the old one is not resumed.

Automatic evidence-gap acquisition, 2026-12-08
--------------------------------------------
The frozen legacy census made four incomplete scans, repeatedly changing the
start chapter instead of continuing next_cursor. Chapters 1835 and 1836 were
already declared required, but validation checked preprocessing coverage,
not whether this question retrieved their source. Request five switched to a
final-only packet under the conservative byte-based budget estimate; the final
known cost was USD0.269820, below the USD0.50 cap. There was no deterministic
step converting these known acquisition gaps into more local retrieval.

reader-compact-harness-v2.4 / reader-tools-v1.2 now checks these gaps before
planning and before delivering an answer. It reads required chapters without
source, resumes exact unfinished read/scan requests using their saved cursor,
and accepts retrieval_gaps containing queries, chapter IDs or paragraph refs.
An explicit query tries the index, then original-text search when the index
has no match. Named acquisition gaps in older unresolved text can propose
lower-priority lookup hints; scope caveats do not expand the question's range.
Source acquisition does not classify deaths, ranks, historical time or counts.

Each question allows at most six automatic local actions and 24,000 new source
characters, within the existing overall source/step caps. Cursors must advance;
identical failed attempts are not retried. Scope violations, zero hits and
remaining gaps stay explicit. The budget-limited final packet is built after
local acquisition. A candidate answer that preceded new evidence must be
reviewed again within its existing model cap. If no model call remains, the
job saves the evidence and stops instead of delivering the stale answer.
A checkpoint flag preserves this rule if acquisition is interrupted.

Offline replay of all ten frozen terminal states uses the real local book and
the saved decisions, required chapters and cursors. The legacy census performs
six local actions, adds 273 paragraphs / 14,221 source characters, and retrieves
both previously absent final-death passages. All 11 existing census probes are
now retrieved and visible. A separate replay removing required-chapter and
final-gap hints still finds both deaths by continuing the saved scan cursor.
No probe reference is passed to the acquisition controller; references are
only checked afterward. Raw source is not a new answer or a new accuracy score.

Reproduce without any network or model access:
.venv/bin/python scripts/replay_gap_retrieval.py
Private report, source packets, new checkpoints and attempt traces:
data/offline-gap-retrieval/2026-12-08/
All 80 original experiment files retain their hashes. New API expense is zero.
