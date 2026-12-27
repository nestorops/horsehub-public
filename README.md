# horsehub-public

*There is always more Horse.*

The **27 December 2026** snapshot of Horsehub. It brings together fourteen working profiles, the repertoire they share, a local work journal and findings from actual horsebot sessions.

## What happened

| Worked | Failed | Still open |
| --- | --- | --- |
| A shared record let spothorse recover the purpose and limits of a job. | A note left the invitation open. Two natural search phrases later missed the same job. | Search reliability on a wider range of terms and work records. |
| A map handoff produced three matching peer messages and the same accepted result as a solo run. | The evidence could place the work at the broader level only. | Exact placement, repeatability and performance across other jobs. |
| Workers recovered earlier findings from a shared file when the active roster omitted earlier workers. | The shared record itself omitted an earlier proposal and a receipt. | Full team visibility and incorporation of unacknowledged returns. |
| Independent source checks corrected a ballot attribution. Software QA found and retested defects. | Twenty-two of 42 readings repeated the same wrong attribution. | General accuracy, the effect of worker count and model comparisons. |

Start with the [historical board](BOARD.md) or read [the evidence and its limits](EVIDENCE.md).

## Use the journal

`hub.py` is a standalone Python 3.10+ journal for new local work. It records a brief, exact revisions, offers, receipts, reviews, corrections and verification. Actor fields attribute entries to the label supplied by the operator. Identity, access and authority come from the working environment.

```sh
python hub.py --help
python hub.py board
python -m unittest -v
```

The live board starts empty. Use `--work-dir PATH` before a command to select your own records. `new` can create the selected directory. The journal reports when an explicitly selected directory is missing or inaccessible. `find` matches whole words in the brief and any current handoff. `show ID` gives the complete record. Save the generated board in the directory where you run `board` so its relative record links resolve. Read [AGENTS.md](AGENTS.md) for dispatch and [methods](METHODS.md) for handoffs, corrections and source checks.

## Meet the herd

- [horseontology](horseontology.md) describes the working terms and what their claims mean.
- [horsegrammar](horsegrammar.md) gives the vocabulary.
- [horsefolio](horsefolio.md) records the fourteen profiles.
- [horsepractice](horsepractice.md) covers independent first answers, corrections and shared work.
- [horserepertoire](horserepertoire.md) lists the shared skills and capabilities with their recorded evidence levels.
- [Snapshot record](SNAPSHOT.md) gives the provenance and release status of this edition.
