# Champollion

Champollion helps you translate a whole book from its original language and check that nothing was lost along the way.

[Website](https://paretocybernetics.com/projects/champollion/) · [Method](docs/method.md) · [First translation](docs/authoring.md) · [Releases](https://github.com/michael-berardi/champollion/releases) · [Changelog](CHANGELOG.md)

In a translation as long as a book, a paragraph can go missing or a number can change without anyone noticing. Champollion is a way of working and a set of tools that help translators and editors catch it. The original, each translation, your sources and your reviews stay together in one folder. The tools point out missing sections, changed numbers and source files that no longer match your records.

The tools cannot judge how good a translation is. A person has to review it, and Champollion keeps a record of that review.

It grew out of [Mouseia](https://mouseia.org), an open library that puts original texts beside new translations.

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

This makes a folder for your project. Add the original and your translation as the [first translation guide](docs/authoring.md) shows. Then, from the folder where you started, check your work and see what is still missing:

```sh
champollion check --root my-translation
champollion report --root my-translation
```

There is also an [example](examples/latin-to-spanish), from Latin into Spanish.

## What it checks

- Missing translations, headings that do not match, and changed reference numbers.
- Missing, changed or incomplete sources.
- Sections that are much shorter than expected, and identical sentences in different translations.
- Scanning errors, broken quotation marks, and names spelled in different ways.

Some of these checks are off until you [choose them for your project](docs/adopting.md). Checking never changes your text.

## What else it does

- [Give parts of a book to helpers](docs/ai-workers.md) and put the results back together.
- [Review against the original](docs/review.md) and apply confirmed corrections.
- [Check summaries](docs/summaries.md) against the finished translation.
- [Make PDF and EPUB books](docs/export.md) on macOS or Linux.

## Privacy

- Your texts are never uploaded, and there is no telemetry.
- In a terminal, there is one anonymous update check a day. Set `CHAMPOLLION_NO_UPDATE_CHECK=1` to turn it off.
- [PRIVACY.md](PRIVACY.md) lists every file Champollion writes.

## More

[The full method, step by step](SPEC.md) · [Common questions](docs/faq.md) · [Use it in your own project](docs/adopting.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License

The code is [MIT](LICENSE). The written method and the documentation are [CC BY 4.0](LICENSE-docs). Original texts keep [their own rights](THIRD-PARTY.md). Champollion is part of [Pareto Cybernetics](https://paretocybernetics.com/projects/champollion/).
