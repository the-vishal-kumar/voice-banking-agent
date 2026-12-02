# 7. FAQ by lexical retrieval, not embeddings

Status: accepted, 2 Dec 2026

## Context
Callers ask policy questions (fees, disputes, lost cards, KYC, service hours). The answers live in five short documents under `seed/policies/`, about 700 words, which become 42 chunks. The agent needs the right chunk in front of the LLM, and needs to know when there isn't one.

## Decision
BM25 in the standard library, built once at import in `agent/faq.py`. No model, no vector store, no new container.
- **Chunks.** One per list item under its nearest heading, text `"{H1}: {H2}: {item}"`. A plain paragraph under a heading (the "Unrecognised transactions" section) is one chunk. Ids look like `fees-and-charges#atm-use-2`.
- **Tokens.** Lower case `[a-z0-9]+`, with a light suffix strip (`ing`, `ed`, `es`, `e`, `s`, keeping at least 3 letters; revised 2 Dec 2026, see below), English function words and `bank gyaan customer fictional demo` removed. Heading tokens count twice.
- **Score.** BM25 with k1 = 1.2 and b = 0.75.
- **A hit** needs all three: top score at least `FAQ_MIN_SCORE`; at least 2 distinct query terms in the top chunk (1 if the query has 2 or fewer content terms); at least half of the query terms matched.
- **What the LLM gets.** The top chunk, plus the second if it scores at least 0.6 times the top, and an instruction to answer only from them. A miss returns nothing: Vaani speaks the "no answer" line and there is no second LLM pass.

| Option | Memory | Added latency per FAQ turn | Verdict |
|---|---|---|---|
| BM25 in the standard library, built at import | about 0 MiB (~40 chunks, under 100 KB) | under 1 ms | **chosen** |
| Self-hosted multilingual embedding model in each agent job process | about 120-470 MB weights plus about 100 MiB runtime per process; 3 processes cost about 600-700 MiB, and the agent has 1408 MiB against a 963 MiB peak | +20-60 ms per embed (estimate) | rejected: breaks the agent limit and eats more than half the 1120 MiB reserve (1152 MiB when this was decided, before LiveKit took 32 MiB of it) |
| The same model in its own container, with pgvector | about 300 MiB new container (estimate) | +20-60 ms plus an HTTP hop | rejected: 27% of the reserve for about 40 short passages |
| Hosted embeddings API | 0 | +150-350 ms network, a new secret and a new provider | rejected |

pgvector and embeddings were dropped for memory, not for quality: with 5 documents the corpus is too small for semantic search to beat keywords, and the memory is better spent on the live calls.

## FAQ_MIN_SCORE
`FAQ_MIN_SCORE = 1.564`, set from the 16 labelled keyword queries in `tests/test_faq.py`: midway between the lowest positive top-1 score (3.128, "card transaction I did not make") and the highest negative top-1 score (0.0: the four off-topic queries share no word with any chunk). The other two rules (two matched terms, half coverage) do most of the rejecting; the score is a floor. `test_min_score_sits_between_positives_and_negatives` fails if the documents change enough to move either side.

Results on the labelled set: keyword queries 12 of 12 at top-1, natural question text 12 of 12, negatives 4 of 4. The first version dropped only a trailing `s`, as the spec had it: that scored 11 of 12 and 10 of 12, and in the eval a real query from the model, "KYC expired update process", missed "KYC has to be updated" and Vikram heard "I don't have information on that". Revised 2 Dec 2026 to the suffix strip above; the threshold did not move.

## Grounding check
The LLM only phrases the answer; code checks it before it is spoken (`grounded_answer`):
- every number group in the answer (digits with `,` or `.` inside) must appear in the source text, compared with commas removed;
- the answer must not be empty, and must not be the bare "I'm not sure about that one." sentence;
- a failed check speaks the fixed "unsure" line instead and counts as a miss.
A passing answer has its rupee amounts spoken in words (`₹1,00,000` becomes "one lakh rupees"). Words such as "five" are not checked, which is the known gap of a number-only check.

## Consequences
- An FAQ turn pays a second LLM pass, about +0.6-0.9 s over a normal LLM turn. Retrieval itself is under 1 ms. Only FAQ turns pay it, and a miss pays nothing.
- Paraphrase and Hinglish rely on the LLM writing English keywords for the search ("card kho gaya" becomes "lost stolen card block"). A caller's own wording is never searched in another language.
- A query that shares few words with the documents misses and gets the fixed "unsure" line, which is the safe failure for a bank.
- The index is rebuilt at import, so editing a policy file takes effect on the next agent start, and ids can change when list items are added or reordered.
- Replies stay in English, so `service-hours.md` says voice support is "in English", not "in English and Hindi".
