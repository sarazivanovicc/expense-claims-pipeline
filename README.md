# Expense claims pipeline

A command-line pipeline that reads employee expense claims and their PDF documents. For each claim it determines the category, the amount in EUR and a decision (`APPROVED`, `REJECTED` or `MANUAL_REVIEW`) with a short explanation.

**The AI interprets each document, and plain code makes the final decision.**

## How to run

You need Python 3.12 or newer and a free Gemini API key from [aistudio.google.com/api-keys](https://aistudio.google.com/api-keys).

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
# open .env and set GEMINI_API_KEY
.venv\Scripts\python main.py
```

macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
# open .env and set GEMINI_API_KEY
.venv/bin/python main.py
```

The key is read from `.env`, which git ignores, or from the `GEMINI_API_KEY` environment variable. A full run takes about four minutes because of the free tier limits, and writes `results.csv`.

| Command | What it does |
|---|---|
| `main.py --ids 1,13,33 --output sample.csv` | processes only some claims and leaves `results.csv` as it is |
| `main.py --no-cache` | asks the model again instead of using saved answers |
| `check_results.py` | compares `results.csv` with the expected answers |
| `-m unittest` | runs the tests, with no network and no API key |

## AI model

The pipeline uses Google Gemini, model `gemini-flash-lite-latest`.

- The free tier allows about 500 requests a day, and one run needs 40.
- It can return JSON that follows a given schema, so the answer is easy to check in code.
- The task is short text extraction and interpretation, which does not need a larger model.

The model can be changed with `GEMINI_MODEL` in `.env`. The API is called with the Python standard library, so the only dependency is `pypdf`.

## How the pipeline arrives at its results

```
claims.csv + PDF -> text (pypdf) -> Gemini returns facts as JSON -> validation -> policy rules -> results.csv
```

| The AI decides (needs interpretation) | The code decides (exact rules) |
|---|---|
| category of each line item | category with the largest total |
| whether an item is alcohol or personal | limits per meal, night and purchase |
| public transport or taxi | whether the claimed amount matches the document |
| number of nights, client's name | duplicates and credit notes |
| whether the business purpose is clear, unclear or suspicious | the final decision |

The model understands that "plum brandy" is alcohol, or that a taxi at 03:10 on a Saturday does not fit a business meeting. Limits and amounts are better left to code, where the same facts always give the same decision and every rule can be tested.

The model never sees the claimed amount or the employee's name. It reads the total only from the document, so it cannot adjust it to fit the claim.

### Order of the rules

1. Duplicates, credit notes, currencies other than EUR and amounts that do not add up go to `MANUAL_REVIEW`.
2. A rule that is certainly broken gives `REJECTED`: alcohol, personal items, a different claimed amount, or a meal or night over the limit.
3. An unclear or suspicious purpose, missing information, and equipment, software and services over 200 EUR go to `MANUAL_REVIEW`.
4. Everything else is `APPROVED`.

### Limits and errors

- Requests are at least 4.5 seconds apart, about 13 per minute.
- HTTP 429, 5xx errors and timeouts are retried up to four times, with growing pauses.
- An answer that does not match the schema is requested once more.
- If a PDF cannot be read or the AI still fails, the claim goes to `MANUAL_REVIEW` with a note, and the run continues. The category is then `other` and the amount is copied from the claim.
- After three failed claims in a row because of the service, the remaining claims without a saved answer go to `MANUAL_REVIEW` without more calls.
- Valid answers are saved in `cache/`, so a repeated run does not use the daily limit.

### Assumptions

The policy leaves some cases open. This is how they are handled:

- `amount_eur` is the amount on the document, not the one in the claim.
- A claimed amount that does not match the document is rejected, because the policy says it must match.
- A vague description such as "misc" goes to manual review, because the employee may still explain it.
- All claims that share a document go to review, not only the later one.
- Limits apply to each category on the document, not to the whole total, so a hotel bill with dinner and parking is not treated as one expensive night.
- A document with any alcohol or personal item is rejected as a whole.

### Known limitations

- Every run replaces the output file, even if the AI service was down. `check_results.py` reports claims that were not analysed.
- The reasoning names the rules that were checked, not every line item.

## Files

| File | Purpose |
|---|---|
| `main.py` | loads the input, runs the steps, saves the results |
| `ai.py` | prompt, Gemini call, retries, validation, saved answers |
| `rules.py` | expense policy and the final decision |
| `data/policy.json` | policy text for the prompt and limits for the code |
| `check_results.py`, `tests/expected.csv` | comparison with the expected answers |

## Protection from regressions

A change of the prompt or the model can fix one claim and break another, so there are two levels of checks.

**Already in the repository**

- Unit tests cover the policy limits, retries and invalid answers without calling the API.
- `tests/expected.csv` holds the expected category, amount and decision for all 40 claims. They were written from the documents and the policy before the first full run. After a change, run `main.py --no-cache` and then `check_results.py`, which lists every difference and exits with an error if there is one.

This already helped. In the first full run the model marked a taxi ride as unclear because the client was not named, although the policy asks for a name only for client meals. The comparison showed it, the prompt was corrected, and the next run matched all 40 answers.

These 40 answers follow the assumptions above, and the prompt was adjusted on the same documents. A full match therefore shows that nothing changed, not how accurate the pipeline is on new documents.

**What I would add**

- A separate set of documents that is never used while the prompt is being edited.
- Several runs of the same set, because the model's answers can vary, and a report of claims that change between runs.
- Separate scores for category, amount and decision. A wrong `APPROVED` would count as the most serious error.
- A fixed model version instead of the `latest` name, so the model changes only on purpose.
- An automatic check in CI for every change of the prompt, model or rules.

## What I would improve with more time

- Scanned documents: send the PDF itself to the model when it has no text.
- Other currencies: convert to EUR with the exchange rate on the date of the document.
- Partial approval, for example a meal without the alcohol on the same receipt.
- Save the facts behind each decision next to the result, so a reviewer can see them.
- A small page where a manager can go through the `MANUAL_REVIEW` claims.
