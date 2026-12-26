# RAG Retrieval Evaluation

_Run on 27 December 2026 against the current `main` code. This replaces the report from 28 July 2026, which was wrong (see "Correction")._

## Summary

| What was tested | Result |
|---|---|
| **Retrieval**: did search return the passage that answers the question? | **6 of 6** answerable questions |
| **Answer quality**: did the AI use that passage correctly? | **Not tested** (see "Not yet tested") |

The correct passage was ranked first for five questions and second for one.

## Method

- Eight questions about the library's rules, the same ones as in the July report.
- The knowledge base in `knowledge_base/` was indexed from scratch (23 chunks). Each question went through `search_knowledge_base`, which combines vector and BM25 keyword search and returns three passages.
- A question passes if one of the three passages contains the sentence in `library_rules.txt` that answers it.
- Redis caching and the Notion lookup were turned off, so results come only from the local knowledge base.

## Results

| # | Question | Passage needed | Rank | Retrieval |
|---|---|---|---|---|
| 1 | Can I bring guests inside the library? | "Guests/relatives of Library members are not allowed inside the Library." | 1 | Pass |
| 2 | What happens if a female member stays past 5:00 PM? | "The first section will be exclusively reserved for ladies after 5:00 pm." | 1 | Pass |
| 3 | Am I allowed to eat inside the library? | "Eatables are to be consumed in the Café only." | 1 | Pass |
| 4 | What shoes are male members allowed to wear? | "Shoes, Joggers, sandals (no chappals or slippers)." | 2 | Pass |
| 5 | Can I use the internet section to run my freelance business? | "Library computers are meant for studies and not for business activities…" | 1 | Pass |
| 6 | Is parking free? | "Secured parking of vehicles is at your own risk in the Parking Area." The rules give no price. | 1 | Pass |
| 7 | How much does a new membership card cost? | None: no price is given. The membership guide says the card is digital and no physical card is required. | n/a | Not scored |
| 8 | Can I borrow a laptop from the library? | None: laptops are not mentioned. | n/a | Not scored |

Questions 7 and 8 check whether the assistant admits it doesn't know. That depends on the AI's answer, so retrieval alone can't score them.

## Not yet tested

Answer quality could not be measured. The model set in the code, `gemma-4-31b`, has been archived by the provider, and the API account had no remaining quota for the models that are available.

## Correction

The July report marked all eight questions as failed. That was a fault in the test script, not the assistant:

- The chat server sends a welcome message and a `[DONE]` signal when a client connects.
- The script treated that greeting as the answer to every question and stopped listening before the real reply arrived.

The July report blamed the index and the agent routing. Neither was the cause of those results.

## Limits

Eight questions on one rules document is a small check, not a benchmark.
