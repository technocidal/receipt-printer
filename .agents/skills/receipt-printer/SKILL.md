---
name: receipt-printer
description: >-
  Fix a Kaufland digital receipt PDF for printing: strips the light-blue
  points banner, re-fits the receipt onto exactly 1 A4 portrait page, then
  offers to print it. Use when the user gives a path to a Kaufland receipt
  PDF and wants it printable on a standard office printer.
compatibility: >-
  Requires python3 (>= 3.10) with the pymupdf package installed. Printing
  needs a system print command: CUPS (`lp`/`lpstat`) on macOS/Linux, or
  PowerShell on Windows. On asdf-managed setups, run from a directory with
  a pinned .tool-versions or use the installed python version.
metadata:
  author: technocidal
---

# Kaufland Receipt Fixer

## Input

The user provides a path to a receipt PDF, e.g.:

```
/skill:receipt-printer /Users/technocidal/Downloads/20261206_142513.pdf
```

The argument after the skill name is the receipt path. If no path is given,
ask the user for one before proceeding.

## Step 1: Create the fixed PDF (automatic, no questions)

Run the bundled script with the points banner stripped:

```bash
python3 <skill-dir>/scripts/fix_receipt.py <receipt.pdf> --strip-points
```

Resolve `<skill-dir>` to this skill's directory, so the script is
`scripts/fix_receipt.py` relative to it. Without an explicit output argument
the script writes `<name>_a4.pdf` next to the input. Always pass
`--strip-points`.

Then report the output path and the scale result printed by the script. If the
script prints a WARNING about very small text (receipt too long for one
readable A4 page), surface that to the user.

## Step 2: Printing follow-up question (required)

After the PDF was created successfully, **stop and ask the user** — do not
print without confirmation. Call zero tools in this turn and wait for the
reply:

> The fixed PDF is ready at `<output path>` (1× A4 portrait, points banner
> removed). Want me to print it? If yes, which printer (name or make/model)?

To help the user pick a name, list available printers with the OS-native
command:

- macOS / Linux: `lpstat -p`
- Windows (PowerShell): `Get-Printer | Select-Object Name`

Interpret the reply:

- **A printer name/make**: resolve it to an exact printer name via the
  listing command above, then print:
  - macOS / Linux: `lp -d <printer> -o fit-to-page -o media=A4 -o orientation-requested=3 <output.pdf>`
  - Windows (PowerShell): `Start-Process -FilePath <output.pdf> -Verb Print -PrinterName "<printer>"`

  Then confirm the job was submitted (job id from `lp`, or the
  `Start-Process` result) and tell the user it's printing.
- **No / just PDF**: done, no print job.
