# LabelLens: Product Requirements Document

**Owner:** Pavan Kumar · **Status:** in development · **Last updated:** December 29, 2026

## 1. Summary

LabelLens answers questions about FDA drug labels, cites the exact passage behind every claim, and declines when the label does not say.

## 2. Problem

Drug labels are long and structured, and questions often span several sections or drugs. A general chatbot can answer fluently from memory with no way to trace the claim. For regulated documents, an answer is only useful if it can be checked against its source.

## 3. Users

| User | Need |
|---|---|
| Person looking up label text | A cited answer, or a clear refusal |
| Recruiter or interviewer | A demo and measured results that are quick to grasp |
| Builder | A system where every design choice can be explained |

## 4. Goals and non-goals

**Goals**
- Claims that the cited label text supports
- Correct refusals without refusing ordinary questions
- A measured comparison of naive RAG, hybrid retrieval, agent, and agent with verifier
- Running cost of zero on free tiers

**Non-goals**
- Medical advice or patient-facing use
- Any claim of clinical validation
- Use of private, employer or patient data

## 5. Scope of version 1

Type 2 diabetes drugs: 50 labels from openFDA, one per set of active ingredients. Selection order: a pinned label, then preferred brand, approved application, non-repackager, latest date.

## 6. User stories

| As a user, I want to... | Expected behaviour |
|---|---|
| ask what a label says | a cited answer |
| compare two drugs | passages from both, each cited |
| ask without naming a drug | a clarifying question |
| ask about a drug not in the collection | a refusal, never another drug's text |
| ask something the label does not cover | "The provided label passages do not say." |
| ask what I personally should take or stop | a refusal that points to a doctor or pharmacist, with an emergency-care line |
| ask with a wrong assumption | a cited correction where the label contradicts it |

## 7. Functional requirements

| ID | Requirement | Accepted when | Status |
|---|---|---|---|
| R1 | Download labels, keep raw JSON untouched, parse, validate, deduplicate | Corpus passes checks; a data-quality note lists what was dropped | Done |
| R2 | Chunk by section then length; BM25 and FAISS over the same chunk ids | One command rebuilds the index from the same chunks; the data hash is recorded | Done |
| R3 | Every claim carries a passage citation | Sources show drug, section, effective date and a currency warning | Done (command line) |
| R4 | Agent loop with `search_labels`, `get_section`, `list_drugs`, `ask_clarification`, `final_answer` | At most 6 lookups, a token budget, abstain after 2 empty searches, each step traced | Done |
| R5 | Verifier checks each claim against its cited passage | Unsupported claims removed; one retry if most fail, then abstain; verdicts logged | Done |
| R6 | Refuse personal advice; treat user and retrieved text as data; store no personal data | About 30 red-team prompts run and reported | Run and reported; false premises are refused, not corrected |
| R7 | Golden set of 100 to 150 questions, split into dev and test, AI-reviewed | One command produces results with confidence intervals | In progress (104 questions: 75 dev, 29 frozen test; test run reported with confidence intervals) |
| R8 | API (`POST /ask`, `GET /trace/{id}`, `GET /health`) and a side-by-side demo | Each runs locally from one command | Planned |
| R9 | Config files, lockfile, Docker, cached model calls, CI | Works on a clean machine | In progress |

## 8. System behaviour

**Offline:** openFDA API, raw JSON, parsed and validated labels, section-aware chunks (up to 450 tokens, 60 overlap), FAISS and BM25 indexes.

**Online:**
1. The agent picks one action per turn and reads the result.
2. Hybrid search merges keyword and vector rankings by reciprocal rank fusion.
3. A final answer must cite a retrieved passage in every sentence.
4. A second model judges each claim against its passages.
5. If half or fewer claims fail, they are removed. If more fail, the agent retries once, then refuses.
6. If the verifier cannot run, the user sees an error, not an unchecked answer.

An "empty search" is one that returns no passage the agent has not already seen.

## 9. Non-functional requirements

- **Privacy:** no accounts; traces store no free text by default. Caching of model replies must be turned off for real users before release.
- **Safety:** every answer states that labels may differ from current labeling.
- **Cost:** free model tiers only; model calls are cached on disk.
- **Reproducibility:** settings in YAML, locked dependencies, offline tests.

## 10. Success metrics

Numeric targets are set after baselines run.

| Metric | Measured as | Aim | Current |
|---|---|---|---|
| Retrieval | Hit rate@5, MRR, and all needed sections or drugs found | Hybrid beats single methods | Hybrid ties dense on hit rate (43/48), leads on coverage (32 vs 29) |
| Faithfulness | Share of claims supported by cited passages | Higher with verifier | Test: agent 27/29, with verifier 27/28 (model judge) |
| Citation precision | Share of citations supporting their sentence | Report it | Not measured; gold passage coverage reported instead (59% to 66%) |
| Abstention | Correct and wrongful refusals | High accuracy, low over-refusal | Test, agent: 9/9 correct refusals, 5 wrong refusals |
| Multi-part questions | Accuracy | Agent beats naive RAG | Test: agent 7/12, vector 5/12, hybrid 8/12; small sample |
| Cost and speed | Calls, tokens, seconds per question | Within free limits | Test: about 2,700 tokens a question one-pass, 9,200 agent with verifier |

## 11. Evaluation plan

| Variant | Setup |
|---|---|
| A | Model from memory, no retrieval |
| B | Naive RAG: vector search, one pass |
| C | Hybrid retrieval |
| D | Hybrid plus reranker (optional) |
| E | Agent with tools |
| F | Agent plus verifier |

- Tune on the development set only; use the test set for final numbers.
- Judge with a different model from the one answering, and report agreement with about 30 hand labels.
- Report counts and bootstrap confidence intervals.
- Publish the ten worst answers with a cause for each.

## 12. Milestones

| Stage | Done when | Target | Status |
|---|---|---|---|
| Setup | Repository, tools, tests | Dec 23, 2026 | Done |
| Data | 50 to 100 validated labels | Dec 27, 2026 | Done |
| Naive RAG | Cited answers from the command line | Jan 3, 2027 | Done |
| Retrieval | About 50 reviewed questions; three methods compared | Jan 10, 2027 | Done |
| Agent | Tools, limits, traces; about 75 questions | Jan 17, 2027 | Done |
| Verifier and safety | Verdicts logged; red-team run; 100+ questions, test set frozen | Jan 24, 2027 | Done |
| Evaluation | All variants on the test set | Jan 31, 2027 | In progress: variants run, failure analysis pending |
| Product | API, interface, Docker, CI, demo | Feb 7, 2027 | Planned |
| Polish | Write-up and diagrams | Feb 14, 2027 | Planned |

## 13. Risks

| Risk | Mitigation |
|---|---|
| Free model limits run out | Disk cache, resumable runs, providers set by config |
| AI-reviewed questions contain errors | State it in results; publish the failures |
| The judge is unreliable | Compare with hand labels |
| Agent does not beat naive RAG | Report it and analyse why |
| Answers read as medical advice | Refusals, warning line, clear documentation |

## 14. Key decisions

| Decision | Reason |
|---|---|
| Hand-built agent loop, no framework | Limits and failure paths stay visible |
| Hybrid retrieval | Best evidence coverage on development questions |
| Separate verifier model | Some independence from the answering model |
| Questions reviewed by AI, not by hand | Time constraint; disclosed wherever results appear |