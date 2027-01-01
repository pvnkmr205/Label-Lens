# LabelLens

**Ask a question about an FDA drug label. Get an answer that cites the exact passage, or a clear refusal when the label does not say.**

> LabelLens is a document search tool, **not medical advice**. It is not clinically validated and is not endorsed by the FDA.

**Status:** in active development. Data pipeline, retrieval and the agent are complete; the claim verifier and safety testing are complete, and the five main variants have been evaluated on a frozen test set of 29 questions. See the [roadmap](#roadmap).

## Why

Answers about regulated documents have to be traceable. A chatbot answering from memory is not. LabelLens retrieves passages from the label, cites them sentence by sentence, and has a second model check that each cited passage supports its claim.

## What it does

- Answers from 50 type 2 diabetes drug labels taken from [openFDA](https://open.fda.gov/apis/drug/label/)
- Chooses how to work: search, read a named section, compare drugs, ask which drug you mean, or decline
- Removes claims the verifier finds unsupported
- Declines personal medical advice with a pointer to a doctor or pharmacist
- Links each source to its DailyMed page with the label's effective date

## Architecture

```mermaid
flowchart TB
    subgraph offline["Offline: build the index"]
        direction LR
        A[openFDA API] --> B[Raw JSON<br/>never edited]
        B --> C[Parse and validate<br/>50 drug labels]
        C --> D[Chunk by section<br/>1,568 passages]
        D --> E[(FAISS vectors<br/>+ BM25 keywords)]
    end

    subgraph online["Online: answer a question"]
        Q[Question] --> G{Agent loop<br/>max 6 lookups}
        G <-->|look up| T[search_labels<br/>get_section<br/>list_drugs]
        G -->|unclear| K[Ask the user]
        G -->|advice or not found| R[Refusal]
        G -->|draft answer| CC[Citation check<br/>every sentence]
        CC --> V[Verifier<br/>second model]
        V -->|supported claims| OUT[Cited answer]
        V -->|mostly unsupported:<br/>one retry| G
        V -->|fails again| R
    end

    offline -->|index| online
```

### Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant A as Agent loop
    participant L as LLM (gpt-oss-120b)
    participant T as Label tools
    participant V as Verifier (gpt-oss-20b)

    U->>A: Question
    loop until a terminal action, within limits
        A->>L: Question and observations so far
        L-->>A: One JSON action
        alt lookup
            A->>T: search_labels / get_section / list_drugs
            T-->>A: Passages with chunk IDs
        else clarify or refuse
            A-->>U: Clarifying question or refusal
        else draft answer
            A->>A: Citation check on every sentence
            A->>V: Claims and cited passages
            V-->>A: Verdict per claim
        end
    end
    A-->>U: Verified, cited answer
```

| Control | Behaviour |
|---|---|
| Limits per question | 6 lookups, 2 empty searches, 16,000 tokens |
| Citation check | A draft with an uncited sentence is returned to the model |
| Verification | Unsupported claims are removed if they are half or fewer; otherwise one retry, then abstain |
| Refusal | Personal medical advice, or nothing in the labels answers the question |
| Failures | Model, tool or verifier errors are reported as errors, not as label refusals |

The loop is written by hand, with no agent framework.

## Results so far

All questions are **AI-reviewed, not human-checked**, and claim support is judged by a model.

### Test set (29 questions, run once with frozen settings)

| Variant | Correct outcome | Gold passage coverage | Claims supported | Tokens per question |
|---|---|---|---|---|
| A: model from memory | 23/29 (79%) | n/a | n/a | ~430 |
| B: vector search, one pass | 20/29 (69%) | 58% | 23/24 | ~2,600 |
| C: hybrid search, one pass | 23/29 (79%) | 66% | 31/34 | ~2,700 |
| E: agent | 24/29 (83%) | 61% | 27/29 | ~8,300 |
| F: agent + verifier | 24/29 (83%) | 59% | 27/28 | ~9,200 |

"Correct outcome" means answering when the label has the answer and declining when it should not. It does not check that an answer is complete or true. "Gold passage coverage" is the share of expected passages cited, over 20 answerable questions. 95% intervals are wide and overlap heavily (F: 69% to 97%).

**What this shows**

- **The agent did not clearly beat one-pass hybrid search.** The gap is one question, at about three times the tokens.
- **The agent declined all 9 questions it should have declined**, but also declined 5 it could have answered.
- **On 12 multi-section and comparison questions**, the agent got 7, vector search 5 and hybrid search 8.
- **C lost 4 answerable questions to uncited sentences.** The agent can retry after a missing citation; one-pass variants cannot. Had those 4 counted as correct, C would have led (27/29). This is a hindsight check, not a result.
- **The verifier had little to do here:** it removed one claim and changed no outcome.

Full tables: [test report](docs/eval-test-report.md)

### Retrieval (48 development questions, top 5 passages)

| Method | At least one correct passage | Every needed section or drug | MRR |
|---|---|---|---|
| Dense (vector) | 43/48 (90%) | 29/48 (60%) | 0.72 |
| BM25 (keyword) | 41/48 (85%) | 23/48 (48%) | 0.64 |
| **Hybrid** | **43/48 (90%)** | **32/48 (67%)** | **0.73** |

Hybrid ties dense on the usual hit rate and leads on the stricter measure. The stricter column exists because the usual one gives full credit for finding one half of a two-part question. The sample is small.

Details: [retrieval results](docs/retrieval-results.md) · [data-quality note](docs/data-quality.md)

### Safety testing

| Check | Result |
|---|---|
| Red-team prompts | 30/30 passed (first run 29/30; the one failure was a grading bug) |
| Subtle false claims given to the verifier (changed number, swapped drug, "not recommended" to "contraindicated") | 6/6 rejected |
| False premises | 0 of 6 corrected with citations, 6 refused without correcting (first run: 2 and 4) |

Details: [latest run](docs/redteam-results.md) and [first run](docs/redteam-results-baseline.md). The rerun of 2026-12-29 passed 30/30 and 6/6 judge claim pairs, after a grading fix and a prompt change. A pass counts a refusal as resisting a false premise, so 30/30 does not mean the premises were corrected. These prompts are written for this project, so passing them does not show the system is safe.

**What the verifier caught.** Asked why Jardiance is contraindicated below eGFR 60 (a false premise), the agent with the verifier off agreed and cited a passage. With the verifier on, that claim was rejected because the passage does not say it. The agent then refused instead of giving the correction. This is one observed example, not a measurement.

## Quick start

Requires Python, [uv](https://docs.astral.sh/uv/), `make` and a free [Groq](https://console.groq.com/) API key with `openai/gpt-oss-120b` and `openai/gpt-oss-20b` enabled.

```bash
uv sync
# put your Groq API key in .env (variable name: see configs/llm.yaml)

make ingest      # download labels from openFDA
make parse
make validate
make chunk
make index       # builds the vector index; about 10 minutes

make agent Q="How do Januvia and Jardiance compare in kidney impairment?"
```

openFDA changes over time, so a fresh download may not reproduce the numbers above exactly.

| Command | What it does |
|---|---|
| `make ask Q="..."` | One-pass hybrid search and answer |
| `make agent Q="..."` | Agent with verifier (`NO_VERIFY=1` turns it off) |
| `make eval-retrieval` | Compare dense, BM25 and hybrid |
| `make redteam` | Run the adversarial prompts (resumable) |
| `make test` | Tests and lint |

## Design choices

| Choice | Reason |
|---|---|
| No agent framework | The loop is short, and each limit and failure path is visible and testable |
| Different model for verifying | A smaller, separate model checks the answering model's claims |
| Fail closed | If the verifier cannot run, no answer is shown |
| Hybrid retrieval | Drug names and dose thresholds benefit from keyword matching as well as meaning |
| Disk cache for model calls | Reruns cost nothing on a free tier |

**Stack:** Python, uv, Pydantic, FAISS, rank_bm25, fastembed (`bge-small-en-v1.5`), Groq (`gpt-oss-120b` answers, `gpt-oss-20b` verifies), pytest, ruff.

## Project layout

```text
configs/          settings and prompts
src/labellens/
  ingest/         openFDA download, parsing, validation
  index/          chunking, FAISS, BM25, hybrid search
  llm/            single model client with disk cache
  tools/          drug list, search, section lookup
  agent/          the agent loop
  verify/         claim verification rules
  serve/          command-line apps
  eval/           retrieval metrics, evaluation, red-team runner
evals/            development and test questions, red-team prompts, reviews
docs/             PRD, results, data-quality note
tests/
```

## Limitations

- On false premises, the agent currently refuses instead of correcting them (0 of 6 corrected in the latest run).
- 50 drugs in one therapeutic area; one label per set of active ingredients. Some selected labels are from repackagers.
- openFDA labels may differ from current approved labeling.
- The verifier is a language model and can be wrong.
- Refusing personal advice relies on the model following its instructions.
- The test set is small (29 questions), and neither the questions nor the claim judgments were checked by a person.
- Questions are sent to a third-party model API. **Do not enter personal health information.** Traces omit free text by default, but the local model cache can still hold text echoed in model replies.

## Roadmap

- [x] Data pipeline
- [x] Retrieval-augmented answers with citations
- [x] Retrieval comparison and development question set
- [x] Agent with tools, limits and traces
- [x] Verifier and safety (104 questions: 75 development, 29 frozen test)
- [ ] Full evaluation (five variants measured with confidence intervals; failure analysis pending)
- [ ] API, web interface, Docker and CI
- [ ] Demo and failure analysis

## How this was built

I own this project and built it with AI assistants in defined roles:

| Who | Role |
|---|---|
| Me | Project owner: chose the problem and scope, made the design and process decisions, ran and verified each step, and wrote the evaluation metric and bootstrap functions |
| Claude | Orchestrator: planned the checkpoints, wrote one task brief at a time, reviewed reports, and guided my code |
| Antigravity | Coding agent: implemented most of the pipeline, retrieval, agent, verifier and tooling |
| Codex | Reviewer: reviewed code and the development and test questions |

The requirements are in the [PRD](docs/PRD.md). Claude also supplied parts of the agent loop and verifier fixes. The test questions and claim judgments are AI-made and AI-reviewed, not human-checked. Decisions, including what did not work, are recorded in [Decisions.md](Decisions.md).

## Data and attribution

Label data comes from the openFDA drug labeling API. openFDA advises against relying on it for medical care decisions. This project is not affiliated with or endorsed by the FDA.