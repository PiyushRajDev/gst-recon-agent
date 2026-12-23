# GST Recon Agent

[![CI](https://github.com/PiyushRajDev/gst-recon-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/PiyushRajDev/gst-recon-agent/actions/workflows/ci.yml)

An Indian business can claim tax credit on a purchase only if the supplier's invoice appears in its monthly GSTR-2B statement. This tool compares a company's purchase books with GSTR-2B, shows how much credit is at risk and why, and gives a Claude agent safe access to the results so a finance team can ask questions.

![Results page on sample data](docs/results.png)

## Results

Measured on 10 synthetic datasets (10,179 documents) whose random seeds were not used while writing the rules. Reproduce with `python -m evals.run_eval --speed`.

| | This tool | Plain lookup on GSTIN, number and tax |
| --- | --- | --- |
| Clean matches found | 100% | 80.2% |
| Documents paired and labelled correctly | 99.96% | not applicable |

It reads, matches and stores 92,362 rows in 4.3 seconds on a 2-core machine. The data is synthetic and I wrote its generator, so real books will score lower. The number is useful for catching regressions, and CI fails if it drops below 99%.

## Quick start

```bash
pip install -e .
recon serve          # open http://127.0.0.1:8000 and choose "Try with sample data"
```

Or from the command line:

```bash
recon sample input
recon run input/tally_vouchers.xml input/gstr2b.json
recon ask run.db "Which suppliers should we chase first?"
```

`docker build -t recon . && docker run -p 8000:8000 recon` also works. Set `ANTHROPIC_API_KEY` to turn on the agent. Everything else runs without it.

## How it works

```mermaid
flowchart LR
  A[Tally XML, CSV or Excel] --> B[Map columns and clean]
  C[GSTR-2B JSON] --> B
  B --> D[(SQLite, one file per run)]
  B -. unreadable rows .-> I[Data issues]
  I --> D
  D --> E[5 SQL matching passes]
  E --> F[Exceptions with next step]
  F --> G[Web page, REST API, Excel]
  F --> H[Claude agent with read-only tools]
```

1. **Read.** Finds the header row under title lines, maps renamed columns from their names and contents, and parses `1,23,456.00`, `(250.00)`, day-first dates and Tally's invalid control characters. Rows it cannot read are listed, never dropped silently.
2. **Match in SQL.** Strict rules go first, so a loose rule never takes a document that a strict one can explain: exact, exact without separators, same invoice with a different value, invoice number written differently, supplier GSTIN mistyped. Window functions accept a pair only when each side is the other's best option.
3. **Explain.** Every rupee of credit ends up as claimable, at risk with a reason, or rounding. A test checks that they add up.
4. **Ask.** The agent calls five read-only tools, including SQL it writes itself.

## Design decisions

- **AI does not do the matching.** Tax figures must be repeatable and explainable, so matching is SQL. The agent investigates results and drafts messages.
- **Amounts in AI answers are checked in code.** Every rupee figure must appear in a tool result. If one does not, the agent gets one chance to correct it, and then the figure is shown as not confirmed.
- **Model-written SQL is contained.** The connection is read-only, an SQLite authorizer allows only reads, and each query has a row cap and a time limit. Each run has its own database file, so a query cannot reach another customer's data.
- **Guesses wait for a person.** A match based on spelling alone is marked "Confirm match" and its credit stays at risk.
- **Money is integer paise.** Comparing within one rupee should not depend on floating point.

[Architecture notes](docs/architecture.md) cover each rule and its trade-offs. The [onboarding guide](docs/onboarding.md) is what I would follow with a new customer.

## Tests

```bash
pip install -e ".[dev]"
pytest --cov=recon
```

The tests cover each matching rule, hostile inputs (XML entity attacks, Excel formula injection, destructive SQL) and the agent loop through the real Anthropic SDK against a local stand-in. CI also runs strict type checks, the accuracy check and a Docker smoke test.

## Limits

- Not yet tried with a real GSTR-2B download, a real Tally export or a live Claude key. The GSTR-2B field names come from commonly documented exports, not an official schema.
- Amendment tables (B2BA, CDNRA), ISD and imports are reported as not read. Reverse-charge invoices are treated like any other.
- One period at a time: an invoice reported late shows as missing until the next statement is loaded.
- There is no login. Run it on your own machine or behind an authenticated proxy, not on the open internet with real tax data.
- It finds differences. It does not decide eligibility under section 17(5) or replace a tax adviser.

## Author

Designed and built by [Piyush Raj](https://github.com/PiyushRajDev), using AI-assisted development with Claude. MIT licence.
