# cp4 functional correctness review

## High

### 1. An answer can cite a passage for a different drug or an unsupported claim

`src/labellens/agent/loop.py:230-237` and `src/labellens/serve/agent.py:139-175` check that IDs were retrieved and appear in the answer. They do not check that the cited passage belongs to the requested drug or supports the claim. An unfiltered search can return other drugs, and a valid ID for one of those results is sufficient for acceptance. This is a limitation of the current cp4 validator; claim verification is scheduled for cp5.

Reproduce with a fake search returning `{"chunk_id":"other","drug":"OTHER","text":"Unrelated"}`, then a final answer `{"action":"final_answer","kind":"answer","answer":"Requested drug dose [other].","cited_ids":["other"]}`. With `check_answer` enabled, `run_agent` returns `answer`.

Add a regression test for a named drug and an unrelated retrieved passage. Check drug identity for named-drug questions and verify claim support before treating a citation as evidence. Preserve multi-drug comparisons.

## Medium

### 2. Model and tool exceptions escape the loop

`src/labellens/agent/loop.py:135-137, 168-185` invokes the chooser and tools without handling exceptions. `src/labellens/serve/agent.py:524-530` saves a trace only after a successful return. An API failure therefore terminates the CLI without the normal outcome or trace.

Reproduce by passing a chooser that raises `RuntimeError("API failed")` to `run_agent`; the exception propagates. Existing bad-JSON tests cover a returned malformed value, not a raised exception. Add tests for a failed model call and failed tool call, and define a bounded failure outcome for expected errors.

### 3. Extra cited IDs produce sources that the answer never cites

`src/labellens/serve/agent.py:145-175, 374-386` checks each segment for a listed citation but does not require every listed ID to occur in the answer. The formatter prints every listed ID as a source.

Reproduce with `check_answer("Claim [c1].", ["c1", "c2"])`, which returns `None`. If both IDs were retrieved, the loop accepts the answer and prints both sources. Add a test requiring the set of inline IDs to equal the returned ID set.

### 4. Malformed drug filter becomes an unfiltered search

`src/labellens/agent/loop.py:173-179` converts a non-string drug field to an empty string and passes `None` to search. An explicitly supplied invalid filter should be distinguished from an omitted optional filter.

Reproduce with `{"action":"search_labels","query":"dose","drug":123}` and inspect the tool call: it receives `("dose", None)`. Existing tool tests exercise unknown string names, not malformed action fields. Add a case that expects a rejected action and no search.

### 5. Source metadata can come from a different chunk collection

`src/labellens/tools/labels.py:212, 268-278` loads the toolkit chunk map separately from the index configuration. `src/labellens/serve/agent.py:375-389` prefers the toolkit map over the retrieved step. If the configured files differ while sharing an ID, printed source details and passage text can differ from the text the model saw. The default paths currently agree.

Reproduce with an in-memory toolkit and retrieved step containing the same ID but different text or metadata, then call `format_agent_output(..., show_passages=True)`. It prints the toolkit version. Add a mismatch test and bind the source map to the retrieved index or reject inconsistent collections.

## Budget behavior and test coverage

- `src/labellens/agent/loop.py:130-137` checks the token budget before a call and adds the reported usage afterward. A single call can exceed the remaining budget, and a terminal answer from that call is accepted. This is explicitly documented at lines 102-103. `tests/test_agent_loop.py` already checks stopping before the next call after an overshoot. If the configured limit must be a hard cap, pass a remaining allowance to the client and test the terminal-call boundary.
- Existing tests cover filtered search, ordered sections, six lookups, two empty searches, malformed returned actions and citation syntax. They do not establish claim support, equality of inline and listed IDs, exception recovery, or source-map consistency. The loop tests that omit `check_answer` do not exercise inline citation validation.

## Verification

Ran pytest and Ruff with bytecode and pytest cache disabled. **124 passed**. Ruff lint and format checks passed. Windows emitted an ignored `pyreadline3` console-destructor error after pytest. No test split was opened.
