# Champollion

Translate an entire book from the original. Check every section for omissions, changed references and suspiciously short translations.

**One Homer [audit](docs/registers.md) found that 53–77% of the plain-English lines across five books had been copied from another translation.**

[Website](https://paretocybernetics.com/projects/champollion/) · [Guide](docs/guide.md) · [Method](docs/method.md) · [Releases](https://github.com/michael-berardi/champollion/releases) · [Changelog](CHANGELOG.md)

## Why Champollion

- **Whole-book checks, not spot checks.** Every unit is checked for missing translations, mismatched headings and changed reference numbers.
- **Evidence you can show.** Original, translations, source files and reviews stay together in one folder, with SHA-256 hashes on your sources.
- **Two readings before a fix.** A correction is applied only after a second reader confirms it, and only if it passes guard rules.
- **Your sense of the text stays human.** A clean report never counts as approval: the publication gate stays blocked until a review is recorded.
- **Finished books.** Export PDF and EPUB editions, including right-to-left Arabic and Hebrew.

Champollion grew out of [Mouseia](https://mouseia.org), an open library that puts original texts beside new translations.

## Install

You need Python 3.9 or newer. On macOS and Linux:

```sh
curl -fsSL https://github.com/michael-berardi/champollion/releases/latest/download/install.sh | sh
```

On Windows, in PowerShell:

```powershell
irm https://github.com/michael-berardi/champollion/releases/latest/download/install.ps1 | iex
```

[Other ways to install](docs/guide.md#install-and-try-it)

## First use

```sh
champollion init my-translation
```

This creates the project folder, a local profile and an empty source list. Add your original and translation as the [first translation guide](docs/authoring.md) shows, then check the work and see what is still missing:

```sh
champollion check --root my-translation
champollion report --root my-translation
```

To see a finished result, clone the repository and check the [Latin-to-Spanish example](examples/latin-to-spanish): it reports no mechanical errors, and publication stays blocked until someone reviews it.

## What you can do

- **Catch gaps in the text:** missing or unusually short sections, and identical sentences across translations.
- **Catch scan and copy damage:** scanning debris, broken quotation marks and names spelled in different ways.
- **Test your source:** compare it word by word against a second copy of the same printing.
- **Split a book among helpers**, human or AI, and [put the results back together](docs/ai-workers.md).
- **[Review against the original](docs/review.md)** and apply confirmed corrections, with a record of who reviewed what.
- **[Check study summaries](docs/summaries.md)** against the finished translation, including cut-off text.
- **[Make PDF and EPUB books](docs/export.md)** ready for print and Kindle.

## Compatibility and limitations

- Champollion does not translate and does not judge meaning. People, or the systems you choose, do both.
- Some checks are off until you [choose them for your project](docs/adopting.md). Checking never changes your text.
- Checks and review run on macOS, Linux and Windows. Book export runs on macOS and Linux and needs Chrome or Chromium, plus Poppler for PDF.

## Privacy

- Your texts are never uploaded, and there is no telemetry.
- In a terminal, there is at most one anonymous update check a day. Set `CHAMPOLLION_NO_UPDATE_CHECK=1` to turn it off.
- [PRIVACY.md](PRIVACY.md) lists every file Champollion writes.

## More

[Protocol](SPEC.md) · [Common questions](docs/faq.md) · [Use it in your own project](docs/adopting.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License

The code is [MIT](LICENSE). The written method and the documentation are [CC BY 4.0](LICENSE-docs). Original texts keep [their own rights](THIRD-PARTY.md). Champollion is part of [Pareto Cybernetics](https://paretocybernetics.com/projects/champollion/).
